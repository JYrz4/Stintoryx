"""Native Stintoryx window with the Studio presentation."""

from PySide6.QtCore import QSignalBlocker, QSize, QTimer, Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QTabWidget, QVBoxLayout, QWidget

from stintoryx.core.paths import USER_DIR
from stintoryx.core.version import VERSION
from stintoryx.ui.stintoryx_window import ProductWindow

from .analysis import VIEWS, Analysis
from .glass import MARKS
from .engineer import Station
from .home import Overview
from .native import NativeBridge
from .pages import Garage, PHASES, status
from .parts import action, brand, glass_menu, icon, label, menu_button, panel, scroll
from .skin import COLORS, LOOKS, IDENTITIES, SCALES, STUDIES, THEMES, apply, native_caption
from .surface import Rail, Segments, Stage
from .texts import ui
from .workspaces import PROFILES, Workspaces

PAGES = {
    "home": ("Inicio", "Inicio", "home"), "telemetry": ("Telemetría", "Telemetría", "wave"),
    "engineer": ("Ingeniero", "Ingeniero de carrera", "engineer"), "garage": ("Garaje", "Garaje y reglajes", "garage"),
    "strategy": ("Estrategia", "Estrategia y Pit Wall", "flag"), "coach": ("Entrenador", "Entrenador", "coach"),
    "history": ("Historial", "Historial y análisis", "history"), "radio": ("Radio de texto", "Radio de texto", "radio"),
    "overlay": ("Overlay", "Overlay de pedales y volante", "overlay"),
    "pc": ("Rendimiento", "Rendimiento del equipo", "pc"), "settings": ("Configuración", "Configuración", "settings"),
}

GROUPS = ("strategy", "radio")                         # each opens a new group of the rail
TOOLS = ("radio", "overlay", "pc", "settings")         # pages that do not depend on the recording

# A name is a view of the analysis; a number, a tab of the recording's own page
TELEMETRY_TABS = (("Trazas", "lanes"), ("Circuito", "map"), ("Por tiempo", "time"), ("Varias grabaciones", "many"),
                  ("Detalle de grabación", 0), ("Stint", 1), ("Directo · demo", 2))
GARAGE_TABS = (("Mesa de reglajes", None), ("Detalle del coche", 0), ("Comparar SVM", 1))


class StudioWindow(ProductWindow):
    def __init__(self, settings=None, monitor_factory=None, *, study=None):
        super().__init__(settings, monitor_factory)
        self.setObjectName("StudioWindow")
        self.setDockNestingEnabled(True)
        self.setMinimumSize(940, 660)
        self.resize(1600, 960)
        self.page = self.detail = None
        self.data = None
        self._closing = False
        self.study = study if study in STUDIES else None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(lambda: self.refresh(force=True))
        self.layouts = Workspaces(self, USER_DIR / "config" / "studio.ini")
        settings = self.layouts.settings
        self.look = settings.value("accent", "theme")
        # "theme" and "accent" keep what the user chose before the identities; "appearance" says what is on now.
        earlier = THEMES.get(settings.value("theme", "apex"))
        self.theme = settings.value("appearance", "dia" if earlier and earlier.light else "glass")
        self.mark = settings.value("mark", "rojo")
        self.text_scale = settings.value("text_scale", "normal")
        self.lanes = settings.value(self.layouts.active + "/lanes", True, type=bool)
        self.rail_collapsed = settings.value("rail_collapsed", False, type=bool)
        if self.theme not in THEMES and self.theme not in IDENTITIES:
            self.theme = "glass"
        self.dark = "glass" if self.is_light(self.theme) else self.theme
        if self.mark not in MARKS:
            self.mark = "rojo"
        if self.text_scale not in SCALES:
            self.text_scale = "normal"
        if self.look not in LOOKS:
            self.look = "theme"
        self.animate = settings.value("animate", True, type=bool)
        apply(self, self.layouts.density() == "compact", self.look, self.theme, self.text_scale, self.study, self.mark)
        self._initialize_product()
        self.bridge = NativeBridge(self.race, self)
        for page in (self.settings_page, self.pc):       # the header of this window already says it
            page.findChild(QLabel, "PageTitle").hide()
        for body in (self.settings_page.widget(), self.overlay.widget(), self.pc):
            body.layout().setContentsMargins(0, 4, 12, 12)
            body.setMaximumWidth(1120)
        self._build()
        self._docks()
        self.statusBar().hide()                           # only there while it has something to say
        self.statusBar().messageChanged.connect(lambda text: self.statusBar().setVisible(bool(text)))
        self.bridge.route_changed.connect(self.on_native_route)
        self.bridge.station_requested.connect(self.show_station)
        self.bridge.telemetry_tab_changed.connect(lambda _i: self.sync_subnav() if self.page == "telemetry" else None)
        self.bridge.garage_tab_changed.connect(lambda _i: self.sync_subnav() if self.page == "garage" else None)
        self.bridge.competition_requested.connect(lambda: self.show_panel("competition"))
        self.bridge.data_changed.connect(self.schedule_refresh)
        self.layouts.restore()
        self.apply_appearance()
        self.navigate("home")
        self.poll = QTimer(self)
        self.poll.setInterval(180)
        self.poll.timeout.connect(self.refresh)
        self.poll.start()
        self.refresh()
        self._start_monitor()

    def _build(self):
        root = Stage()
        row = QHBoxLayout(root)
        row.setContentsMargins(12, 12, 0, 12)
        row.setSpacing(0)
        self.setCentralWidget(root)
        rail = self.rail = Rail()
        root.floating = (rail,)
        self.rail_layout, self.nav = rail.lay, rail.group
        self.rail_layout.setContentsMargins(0, 0, 0, 10)
        mark, mast = panel("", horizontal=True, pad=0, gap=11)
        mast.setContentsMargins(25, 18, 0, 14)
        self.logo = label()
        self.logo.setPixmap(brand())
        mast.addWidget(self.logo)
        self.wordmark = label("Stintoryx", "Brand")
        mast.addWidget(self.wordmark)
        mast.addStretch()
        self.rail_layout.addWidget(mark)
        self.rail_layout.addSpacing(8)
        self.buttons = {}
        for key, (title, _, glyph) in PAGES.items():
            if key in GROUPS:                    # session, planning and, at the foot, the tools
                self.rail_layout.addSpacing(16)
            if key == "radio":
                self.rail_layout.addStretch()
            button = action(title, lambda _=False, key=key: self.navigate(key), "RailItem", glyph)
            button.setIconSize(QSize(20, 20))
            button.setAccessibleName(ui(title))
            button.setToolTip(ui(title))
            button.setCheckable(True)
            self.nav.addButton(button)
            self.rail_layout.addWidget(button)
            self.buttons[key] = button
        locked = ui("LIVE bloqueado") + "\n" + ui("Voz apagada")
        self.version_mark = label(locked + f"\nv{VERSION}", "Foot")
        self.lock_mark = label("", "FootMark")             # the folded rail keeps the state, as a padlock
        self.lock_mark.setToolTip(locked)
        self.lock_mark.setAccessibleName(locked.replace("\n", ". "))
        self.rail_layout.addWidget(self.version_mark)
        self.lock_mark.setAlignment(Qt.AlignCenter)
        self.rail_layout.addWidget(self.lock_mark)
        row.addWidget(rail)

        main = QWidget()
        base = QVBoxLayout(main)
        base.setContentsMargins(0, 0, 0, 0)
        base.setSpacing(0)
        top, top_layout = panel("Top", horizontal=True, pad=0, gap=10)
        self.top_layout = top_layout
        top.setMinimumHeight(60)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = label("", "Title")
        self.context = label("Sin grabación", "Context")
        self.kicker = label("", "Kicker")
        for part in (self.title, self.context):           # both give way to the buttons on a small window
            part.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        words.addWidget(self.title)
        about = QHBoxLayout()
        about.setSpacing(12)
        about.addWidget(self.kicker)
        about.addWidget(self.context, 1)
        words.addLayout(about)
        top_layout.addLayout(words, 1)
        self.view_menu = menu_button("Vista")
        self._build_preferences()
        self.demo = label("Demo", "Pill")
        top_layout.addWidget(self.demo, 0, Qt.AlignVCenter)
        self.open_file = action("Abrir grabación…", self.choose_recording, glyph="file")
        self.compare = action("Comparar A/B", lambda: self.navigate("compare"), "Primary")
        self.svm = menu_button("Archivos SVM")
        self.svm.menu().addAction(ui("Cargar base A…"), lambda: self.bridge.choose_setup(False))
        self.svm.menu().addAction(ui("Cargar candidato B…"), lambda: self.bridge.choose_setup(True))
        self.svm.menu().addAction(ui("Seleccionar carpeta…"), self.choose_setup_folder)
        self.viewer = action("Abrir visor 3D", self.open_3d, "Primary")
        self.station_button = action("Volver a la estación", lambda: self.show_page("engineer"), glyph="engineer")
        self.advanced_button = action("Banco de pruebas", self.bridge.open_advanced)
        self.competition_button = action("Competición", lambda: self.show_panel("competition"), glyph="flag")
        for button in (self.open_file, self.compare, self.svm, self.viewer, self.station_button, self.advanced_button, self.competition_button,
                       self.view_menu):
            top_layout.addWidget(button, 0, Qt.AlignVCenter)
        base.addWidget(top)

        body = QWidget()
        self.body = QVBoxLayout(body)
        self.telemetry_nav = self.make_subnav("telemetry", TELEMETRY_TABS)
        self.garage_nav = self.make_subnav("garage", GARAGE_TABS)
        self.body.addWidget(self.telemetry_nav, 0, Qt.AlignLeft)
        self.body.addWidget(self.garage_nav, 0, Qt.AlignLeft)

        self.stack = QStackedWidget()
        self.home = Overview(self.bridge, self.navigate, self.choose_recording, self.investigate)
        self.analysis = Analysis(self.bridge, self.layouts.settings, lambda: self.show_page("telemetry", 0), self.choose_recording,
                                 lambda name: self.show_page("telemetry", name))
        self.garage = Garage(self.bridge, self.open_parameter, lambda: self.show_page("garage", 1),
                             lambda: self.show_panel("vehicle"))
        self.engineer = Station(self.bridge, self.navigate, self.study_stretch)
        self.home_area, self.analysis_area, self.garage_area = map(scroll, (self.home, self.analysis, self.garage))
        self.native_area = scroll(self.race)
        for area, widest in ((self.home_area, 3300), (self.garage_area, 2200), (self.native_area, 2000)):
            area.widget().setMaximumWidth(widest)         # an ultrawide screen gets margins, not stretched forms
            area.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        for element in (self.home_area, self.analysis_area, self.garage_area, self.engineer, self.native_area, self.overlay, self.pc,
                        self.settings_page):
            self.stack.addWidget(element)
        self.layouts.splits = {"telemetry": self.analysis.time.split, "garage": self.garage.split,
                               "strategy": self.race._strategy._pre_split, "engineer": self.engineer.split}
        self.body.addWidget(self.stack, 1)
        base.addWidget(body, 1)
        row.addWidget(main, 1)

    def _build_preferences(self):
        menu = self.view_menu.menu()
        self.workspace_menu = QActionGroup(self)
        self.density_menu = QActionGroup(self)
        self.color_menu = QActionGroup(self)
        self.theme_menu = QActionGroup(self)
        self.mark_menu = QActionGroup(self)
        self.scale_menu = QActionGroup(self)
        self.light_action = menu.addAction(ui("Apariencia clara"))
        self.light_action.setCheckable(True)
        self.light_action.toggled.connect(lambda on: self.change_theme("dia" if on else self.dark))
        menu.addSeparator()
        items = [
            (menu.addMenu(ui("Espacio de trabajo")), self.workspace_menu, PROFILES, self.change_workspace),
            (menu.addMenu(ui("Densidad")), self.density_menu, (("Cómoda", "comfortable"), ("Compacta", "compact")), self.change_density),
            (menu.addMenu(ui("Apariencia")), self.theme_menu, tuple((name, key) for key, (name, _) in IDENTITIES.items()), None),
            (menu.addMenu(ui("Color de marca")), self.mark_menu, tuple((name, key) for key, (name, _) in MARKS.items()), self.change_mark),
            (menu.addMenu(ui("Tamaño de texto")), self.scale_menu,
             (("Reducido", "small"), ("Normal", "normal"), ("Amplio", "large")), self.change_scale),
            (menu.addMenu(ui("Temas anteriores")), self.theme_menu, tuple((m.name, key) for key, m in THEMES.items()), self.change_theme),
            (menu.addMenu(ui("Acento de los temas anteriores")), self.color_menu, tuple((name, key) for key, (name, _) in LOOKS.items()), self.change_look),
        ]
        for sub, group, options, handler in items:
            glass_menu(sub)
            for text, value in options:
                choice = sub.addAction(ui(text))
                choice.setCheckable(True)
                choice.setData(value)
                group.addAction(choice)
            if handler:                                   # the identities and the earlier themes are one choice
                group.triggered.connect(lambda selected, handler=handler: handler(selected.data()))
        self.soft = menu.addAction(ui("Transiciones discretas"))
        self.soft.setCheckable(True)
        self.soft.setChecked(self.animate)
        self.soft.toggled.connect(self.change_motion)
        self.lane_action = menu.addAction(ui("Carriles de telemetría"))
        self.lane_action.setCheckable(True)
        self.lane_action.setChecked(self.lanes)
        self.lane_action.toggled.connect(self.change_lanes)
        self.rail_action = menu.addAction(ui("Plegar navegación"))
        self.rail_action.setCheckable(True)
        self.rail_action.setChecked(self.rail_collapsed)
        self.rail_action.toggled.connect(self.change_rail)
        self.panel_menu = glass_menu(menu.addMenu(ui("Paneles acoplables")))
        menu.addSeparator()
        menu.addAction(ui("Guardar disposición"), self.save_layouts)
        menu.addAction(ui("Restaurar espacio actual"), self.restore_layouts)
        menu.addSeparator()
        menu.addAction(ui("Bienvenida"), self.show_welcome)

    def _docks(self):
        cards, notice = self.bridge.detach_chrome()
        context, info = panel(pad=10)
        for card in cards:
            info.addWidget(card)
        info.addWidget(label(notice, "Caption", True))
        info.addStretch()
        cursor, cursor_layout = panel("", pad=9)
        self.inspector_state = label("", "Kicker", True)
        cursor_layout.addWidget(self.inspector_state)
        self.dock_inspector = self.analysis.time.add_inspector()
        cursor_layout.addWidget(self.dock_inspector, 1)
        tabs = QTabWidget()
        tabs.addTab(scroll(cursor), "Cursor")
        tabs.addTab(scroll(context), ui("Fuentes"))
        tabs.setMinimumWidth(240)
        circuit, details = panel(pad=7)
        details.addWidget(self.bridge.track_status)
        details.addWidget(self.bridge.track, 1)
        for key, title, widget in (
            ("context", "Inspector de sesión", tabs), ("track", "Circuito e instrumentos de pista", circuit),
            ("vehicle", "Instrumentos del coche", self.bridge.vehicle), ("competition", "Centro de competición", self.bridge.competition),
        ):
            dock = self.layouts.add(key, ui(title), scroll(widget))
            if key == "competition":
                dock.setAllowedAreas(Qt.BottomDockWidgetArea)
                dock.visibilityChanged.connect(self.bridge.competition_visible)
            self.panel_menu.addAction(dock.toggleViewAction())

    def make_subnav(self, key, sections):
        frame = Segments()
        for index, (name, detail) in enumerate(sections):
            frame.add(action(name, lambda _=False, key=key, detail=detail: self.show_page(key, detail)), index)
        return frame

    def navigate(self, key):
        if key == "compare":
            self.bridge.open_comparison()
            return self.show_page("history")
        self.show_page(key)

    def on_native_route(self, key):
        if key in ("telemetry", "garage"):
            self.show_page(key, self.bridge.active_subtab(key), select_native=False)
        else:
            self.show_page(key, select_native=False)

    def sync_subnav(self):
        if self.page not in ("telemetry", "garage"):
            return
        bar = self.telemetry_nav if self.page == "telemetry" else self.garage_nav
        if self.stack.currentWidget() is self.native_area:
            self.detail = self.bridge.active_subtab(self.page)
            self.demo.setVisible(self.page == "telemetry" and self.detail == 2)
        if self.page == "telemetry":
            index = VIEWS.index(self.analysis.view_name) if self.detail is None else self.detail + len(VIEWS)
        else:
            index = 0 if self.detail is None else self.detail + 1
        bar.group.button(index).setChecked(True)

    def investigate(self, reference, compared, stretch):
        """From Home to the lanes of those two laps, at the stretch it recommends."""
        self.show_page("telemetry", "lanes")
        self.analysis.focus(reference, compared, stretch)

    def study_stretch(self, row, start_m, end_m):
        """From the engineer to the stretch of the recording that backs what it says."""
        self.analysis.reach(row, start_m, end_m)
        self.show_page("telemetry", "lanes")

    def show_station(self, step):
        self.show_page("engineer")
        self.engineer.reveal(step)

    def show_page(self, key, detail=None, select_native=True):
        if isinstance(detail, str):
            self.analysis.show(detail)
            detail = None
        self.page, self.detail = key, detail
        for route, button in self.buttons.items():
            if route == key:
                button.setChecked(True)
            elif self.nav.checkedButton() == button:
                self.nav.setExclusive(False)
                button.setChecked(False)
                self.nav.setExclusive(True)
            button.setIcon(icon(PAGES[route][2], route == key))
        self.title.setText(ui(PAGES[key][1]))
        self.demo.setVisible(key == "telemetry" and detail == 2)
        self.kicker.setVisible(key not in TOOLS)
        self.telemetry_nav.setVisible(key == "telemetry")
        self.garage_nav.setVisible(key == "garage")
        self.open_file.setVisible(key == "telemetry")
        self.compare.setVisible(key == "telemetry")
        self.svm.setVisible(key == "garage")
        self.viewer.setVisible(key == "garage")
        self.advanced_button.setVisible(key == "engineer")
        self.competition_button.setVisible(key in ("engineer", "strategy", "history"))
        target = {"home": self.home_area, "overlay": self.overlay, "pc": self.pc,
                  "settings": self.settings_page}.get(key, self.native_area)
        if key in ("telemetry", "garage") and detail is None:
            target = self.analysis_area if key == "telemetry" else self.garage_area
        elif key == "engineer" and select_native and detail is None:
            target = self.engineer
        elif target is self.native_area and select_native:
            self.bridge.show_native(key, detail)
        self.station_button.setVisible(key == "engineer" and target is self.native_area)
        self.stack.setCurrentWidget(target)
        self.sync_subnav()
        if self.data:
            self.set_header_state(self.data)

    def set_header_state(self, data):
        status(self.kicker, data.phase, PHASES[data.phase])
        self.kicker.setToolTip(ui(data.source))
        status(self.inspector_state, data.phase, PHASES[data.phase])
        context = ", ".join(value for value in (data.circuit, data.car) if value)
        self.context.setText(context)

    def _show_overlay_page(self):
        self.show_page("overlay")

    def choose_recording(self):
        self.show_page("telemetry", 0)
        self.bridge.choose_recording()

    def choose_setup_folder(self):
        self.show_page("garage", 0)
        self.bridge.choose_setup_folder()

    def open_parameter(self, category, parameter):
        self.show_page("garage", 0)
        self.bridge.show_garage_detail(category, parameter)

    def open_3d(self):
        return self.bridge.open_3d()

    def show_panel(self, key):
        dock = self.layouts.docks[key]
        dock.show()
        dock.raise_()

    def schedule_refresh(self, *_):
        if not self._closing:
            self._refresh_timer.start(0)

    def refresh(self, force=False):
        data = self.bridge.snapshot()
        if data == self.data and not force:
            # Native lap selection changes the label even when the recording is the same.
            self.analysis.sync_lap_picker()
            return
        self.data = data
        self.set_header_state(data)
        self.home.refresh(data)
        self.analysis.refresh(data)
        self.garage.refresh(data)
        self.engineer.refresh(data)

    def change_workspace(self, value):
        self.layouts.switch(value)
        self.lanes = self.layouts.settings.value(self.layouts.active + "/lanes", True, type=bool)
        self.apply_appearance()

    def change_density(self, value):
        self.layouts.set_density(value)
        self.apply_appearance()

    def change_look(self, value):
        self.look = value
        self.layouts.settings.setValue("accent", value)
        self.layouts.settings.sync()
        self.apply_appearance()

    @staticmethod
    def is_light(theme):
        return theme == "dia" or theme in THEMES and THEMES[theme].light

    def change_theme(self, value):
        self.theme = value
        if not self.is_light(value):
            self.dark = value                             # where «Apariencia clara» goes back to
        self.layouts.settings.setValue("appearance", value)
        if value in THEMES:
            self.layouts.settings.setValue("theme", value)
        self.layouts.settings.sync()
        self.apply_appearance()

    def change_mark(self, value):
        self.mark = value
        self.layouts.settings.setValue("mark", value)
        self.layouts.settings.sync()
        self.apply_appearance()

    def change_scale(self, value):
        self.text_scale = value
        self.layouts.settings.setValue("text_scale", value)
        self.layouts.settings.sync()
        self.apply_appearance()

    def change_lanes(self, value):
        self.lanes = value
        self.layouts.settings.setValue(self.layouts.active + "/lanes", value)
        self.layouts.settings.sync()
        self.analysis.time.set_lanes(value)

    def change_rail(self, value):
        self.rail_collapsed = value
        self.layouts.settings.setValue("rail_collapsed", value)
        self.layouts.settings.sync()
        self.update_rail()

    def showEvent(self, event):
        super().showEvent(event)
        native_caption(self, COLORS)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "rail"):
            self.update_rail()

    def update_rail(self):
        closed = self.rail_collapsed or self.width() < 1280
        width = 66 if closed else round(218 * max(1, SCALES[self.text_scale]))
        if self.rail.width() != width:
            self.rail.setFixedWidth(width)
        self.wordmark.setVisible(not closed)
        self.version_mark.setVisible(not closed)
        self.lock_mark.setVisible(closed)
        self.logo.parentWidget().layout().setContentsMargins(20 if closed else 25, 18, 0, 14)
        for key, button in self.buttons.items():
            button.setText("" if closed else "   " + ui(PAGES[key][0]))  # QSS cannot set the icon gap
            if button.property("slim") != closed:
                button.setProperty("slim", closed)
                button.style().unpolish(button)
                button.style().polish(button)

    def change_motion(self, value):
        self.animate = value
        self.layouts.settings.setValue("animate", value)
        self.layouts.settings.sync()
        self.apply_motion()

    def apply_motion(self):
        for part in (self.rail, *self.findChildren(Segments)):
            part.animate = self.animate

    def apply_appearance(self):
        density = self.layouts.density()
        compact = density == "compact"
        apply(self, compact, self.look, self.theme, self.text_scale, self.study, self.mark)
        side = 16 if compact else 24
        self.top_layout.setContentsMargins(side + 2, 2, side, 2)
        self.body.setContentsMargins(side, 6, side, 0)
        self.body.setSpacing(8 if compact else 12)
        self.update_rail()
        self.apply_motion()
        self.lock_mark.setPixmap(icon("lock").pixmap(QSize(20, 20)))
        self.logo.setPixmap(brand())
        self.color_menu.setEnabled(self.theme in THEMES)
        self.mark_menu.setEnabled(self.theme == "glass")
        with QSignalBlocker(self.light_action):
            self.light_action.setChecked(self.is_light(self.theme))
        with QSignalBlocker(self.lane_action):
            self.lane_action.setChecked(self.lanes)
        self.analysis.time.set_lanes(self.lanes and self.study != "engineering")
        for group, current in ((self.workspace_menu, self.layouts.active), (self.density_menu, density), (self.color_menu, self.look),
                               (self.theme_menu, self.theme), (self.mark_menu, self.mark), (self.scale_menu, self.text_scale)):
            for entry in group.actions():
                entry.setChecked(entry.data() == current)
        for route, button in self.buttons.items():
            button.setIcon(icon(PAGES[route][2], route == self.page))
        self.home.density(compact)
        self.analysis.density(compact)
        self.garage.density(compact)
        self.engineer.density(compact)
        self.garage.rebuild()
        if self.data:
            self.home.refresh(self.data)                 # icons of its lists follow the ink
        self.home.update()
        self.analysis.repaint_all()

    def save_layouts(self):
        result = self.layouts.save()
        self.statusBar().showMessage(ui("Disposición guardada." if result else "No se pudo guardar."), 2500)

    def restore_layouts(self):
        self.layouts.reset()
        self.analysis.restore_defaults()
        self.lanes = True
        self.apply_appearance()

    def closeEvent(self, event):
        self._closing = True
        self._refresh_timer.stop()
        self.poll.stop()
        self.layouts.save()
        super().closeEvent(event)

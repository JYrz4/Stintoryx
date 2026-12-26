"""Native Stintoryx window with the Studio presentation."""

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSignalBlocker, QSize, QTimer, Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (QButtonGroup, QGraphicsOpacityEffect,
                               QHBoxLayout, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from stintoryx.core.paths import USER_DIR
from stintoryx.core.version import VERSION
from stintoryx.ui.stintoryx_window import ProductWindow

from .native import NativeBridge
from .pages import Analysis, Garage, Overview, PHASES, status
from .parts import action, brand, icon, label, menu_button, panel, scroll
from .skin import COLORS, LOOKS, SCALES, STUDIES, THEMES, apply, native_caption
from .texts import ui
from .workspaces import PROFILES, Workspaces

PAGES = {
    "home": ("Inicio", "Centro de sesión", "home"), "telemetry": ("Telemetría", "Telemetría", "wave"),
    "engineer": ("Ingeniero", "Ingeniero de carrera", "engineer"), "garage": ("Garaje", "Garaje y reglajes", "garage"),
    "strategy": ("Estrategia", "Estrategia y Pit Wall", "flag"), "coach": ("Entrenador", "Entrenador", "coach"),
    "history": ("Historial", "Historial y análisis", "history"), "radio": ("Radio de texto", "Radio de texto", "radio"),
    "pc": ("Rendimiento", "Rendimiento del equipo", "pc"), "settings": ("Configuración", "Configuración", "settings"),
}

TELEMETRY_TABS = (("Análisis", None), ("Detalle de grabación", 0), ("Stint", 1), ("Directo · demo", 2))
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
        self.theme = settings.value("theme", "apex")
        self.text_scale = settings.value("text_scale", "normal")
        self.lanes = settings.value(self.layouts.active + "/lanes", True, type=bool)
        self.rail_collapsed = settings.value("rail_collapsed", False, type=bool)
        if self.theme not in THEMES:
            self.theme = "apex"
        if self.text_scale not in SCALES:
            self.text_scale = "normal"
        if self.look not in LOOKS:
            self.look = "theme"
        self.animate = settings.value("animate", True, type=bool)
        apply(self, self.layouts.density() == "compact", self.look, self.theme, self.text_scale, self.study)
        self._initialize_product()
        self.bridge = NativeBridge(self.race, self)
        self._build()
        self._docks()
        self.bridge.route_changed.connect(self.on_native_route)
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
        root = QWidget()
        root.setObjectName("RootFrame")
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.setCentralWidget(root)
        rail, self.rail_layout = panel("Rail", pad=13, gap=6)
        self.rail = rail
        mark, mast = panel("", horizontal=True, pad=0, gap=8)
        self.logo = label()
        self.logo.setPixmap(brand())
        mast.addWidget(self.logo)
        self.wordmark = label("STINTORYX", "Brand")
        mast.addWidget(self.wordmark)
        mast.addStretch()
        self.rail_layout.addWidget(mark)
        self.rail_layout.addSpacing(18)
        self.buttons = {}
        self.nav = QButtonGroup(self)
        for key in tuple(PAGES)[:7]:
            title, _, glyph = PAGES[key]
            button = action(title, lambda _=False, key=key: self.navigate(key), "RailItem", glyph)
            button.setIconSize(QSize(18, 18))
            button.setAccessibleName(ui(title))
            button.setToolTip(ui(title))
            button.setCheckable(True)
            self.nav.addButton(button)
            self.rail_layout.addWidget(button)
            self.buttons[key] = button
        self.rail_layout.addStretch()
        extra = menu_button("Más secciones")
        self.extra_menu = extra
        extra.setIcon(icon("settings"))
        extra.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for key in ("radio", "pc", "settings"):
            title, _, glyph = PAGES[key]
            extra.menu().addAction(icon(glyph), ui(title), lambda _=False, key=key: self.navigate(key))
        extra.menu().addSeparator()
        extra.menu().addAction(ui("Bienvenida"), self.show_welcome)
        self.rail_layout.addWidget(extra)
        self.version_mark = label(f"v{VERSION}", "Small")
        self.rail_layout.addWidget(self.version_mark)
        row.addWidget(rail)

        main = QWidget()
        base = QVBoxLayout(main)
        base.setContentsMargins(0, 0, 0, 0)
        base.setSpacing(0)
        top, top_layout = panel("Top", horizontal=True, pad=11, gap=9)
        self.context = label("Sesión local", "Caption", True)
        top_layout.addWidget(self.context, 1)
        self.view_menu = menu_button("Vista")
        self._build_preferences()
        top_layout.addWidget(self.view_menu)
        top_layout.addWidget(label("LIVE OFF", "Badge"))
        top_layout.addWidget(label("VOZ OFF", "Badge"))
        base.addWidget(top)

        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setSpacing(11)
        page_head, head = panel("PageHead", horizontal=True, pad=0, gap=10)
        head.setContentsMargins(0, 1, 0, 9)
        self.page_head = page_head
        left = QVBoxLayout()
        left.setSpacing(1)
        self.kicker = label("", "Kicker")
        self.title = label("", "Title")
        left.addWidget(self.kicker)
        left.addWidget(self.title)
        head.addLayout(left, 1)
        self.open_file = action("Abrir grabación…", self.choose_recording, glyph="file")
        self.compare = action("Comparar A/B", lambda: self.navigate("compare"), "Primary")
        self.svm = menu_button("Archivos SVM")
        self.svm.menu().addAction(ui("Cargar base A…"), lambda: self.bridge.choose_setup(False))
        self.svm.menu().addAction(ui("Cargar candidato B…"), lambda: self.bridge.choose_setup(True))
        self.svm.menu().addAction(ui("Seleccionar carpeta…"), self.choose_setup_folder)
        self.viewer = action("Abrir visor 3D", self.open_3d, "Primary")
        self.advanced_button = action("Banco de pruebas", self.bridge.open_advanced, "Primary")
        self.competition_button = action("Competición", lambda: self.show_panel("competition"), glyph="flag")
        for button in (self.open_file, self.compare, self.svm, self.viewer, self.advanced_button, self.competition_button):
            head.addWidget(button, 0, Qt.AlignBottom)
        self.body.addWidget(page_head)
        self.telemetry_nav = self.make_subnav("telemetry", TELEMETRY_TABS)
        self.garage_nav = self.make_subnav("garage", GARAGE_TABS)
        self.body.addWidget(self.telemetry_nav)
        self.body.addWidget(self.garage_nav)

        self.stack = QStackedWidget()
        self.home = Overview(self.bridge, self.navigate, self.choose_recording)
        self.analysis = Analysis(self.bridge, lambda: self.show_page("telemetry", 0))
        self.garage = Garage(self.bridge, self.open_parameter, lambda: self.show_page("garage", 1),
                             lambda: self.show_panel("vehicle"))
        self.home_area, self.analysis_area, self.garage_area = map(scroll, (self.home, self.analysis, self.garage))
        self.native_area = scroll(self.race)
        for element in (self.home_area, self.analysis_area, self.garage_area, self.native_area, self.pc, self.settings_page):
            self.stack.addWidget(element)
        self.layouts.splits = {"telemetry": self.analysis.split, "garage": self.garage.split,
                               "strategy": self.race._strategy._pre_split}
        self.body.addWidget(self.stack, 1)
        base.addWidget(body, 1)
        row.addWidget(main, 1)

        self.effect = QGraphicsOpacityEffect(self.kicker)
        self.effect.setOpacity(1)
        self.kicker.setGraphicsEffect(self.effect)
        self.transition = QPropertyAnimation(self.effect, b"opacity", self)
        self.transition.setDuration(155)
        self.transition.setStartValue(.47)
        self.transition.setEndValue(1.)
        self.transition.setEasingCurve(QEasingCurve.OutCubic)

    def _build_preferences(self):
        menu = self.view_menu.menu()
        self.workspace_menu = QActionGroup(self)
        self.density_menu = QActionGroup(self)
        self.color_menu = QActionGroup(self)
        self.theme_menu = QActionGroup(self)
        self.scale_menu = QActionGroup(self)
        items = [
            (menu.addMenu(ui("Espacio de trabajo")), self.workspace_menu, PROFILES, self.change_workspace),
            (menu.addMenu(ui("Densidad")), self.density_menu, (("Cómoda", "comfortable"), ("Compacta", "compact")), self.change_density),
            (menu.addMenu(ui("Tema de Studio")), self.theme_menu, tuple((m.name, key) for key, m in THEMES.items()), self.change_theme),
            (menu.addMenu(ui("Tamaño de texto")), self.scale_menu,
             (("Reducido", "small"), ("Normal", "normal"), ("Amplio", "large")), self.change_scale),
            (menu.addMenu(ui("Acento")), self.color_menu, tuple((name, key) for key, (name, _) in LOOKS.items()), self.change_look),
        ]
        for sub, group, options, handler in items:
            for text, value in options:
                choice = sub.addAction(ui(text))
                choice.setCheckable(True)
                choice.setData(value)
                group.addAction(choice)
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
        self.panel_menu = menu.addMenu(ui("Paneles acoplables"))
        menu.addSeparator()
        menu.addAction(ui("Guardar disposición"), self.save_layouts)
        menu.addAction(ui("Restaurar espacio actual"), self.restore_layouts)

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
        self.dock_inspector = self.analysis.add_inspector()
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
        frame, bar = panel("", horizontal=True, pad=0, gap=5)
        group = QButtonGroup(frame)
        for index, (name, detail) in enumerate(sections):
            button = action(name, lambda _=False, key=key, detail=detail: self.show_page(key, detail), "Switch")
            button.setCheckable(True)
            group.addButton(button, index)
            bar.addWidget(button)
        bar.addStretch()
        frame.group = group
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
        index = 0 if self.detail is None else self.detail + 1
        bar.group.button(index).setChecked(True)

    def show_page(self, key, detail=None, select_native=True):
        old = (self.page, self.detail)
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
        self.page_head.setVisible(key != "home")
        self.telemetry_nav.setVisible(key == "telemetry")
        self.garage_nav.setVisible(key == "garage")
        self.open_file.setVisible(key == "telemetry")
        self.compare.setVisible(key == "telemetry")
        self.svm.setVisible(key == "garage")
        self.viewer.setVisible(key == "garage")
        self.advanced_button.setVisible(key == "engineer")
        self.competition_button.setVisible(key in ("engineer", "strategy", "history"))
        target = {"home": self.home_area, "pc": self.pc, "settings": self.settings_page}.get(key, self.native_area)
        if key in ("telemetry", "garage") and detail is None:
            target = self.analysis_area if key == "telemetry" else self.garage_area
        elif target is self.native_area and select_native:
            self.bridge.show_native(key, detail)
        self.stack.setCurrentWidget(target)
        self.sync_subnav()
        if self.animate and old != (key, detail) and key != "home":
            self.transition.stop()
            self.transition.start()
        else:
            self.effect.setOpacity(1)
        if self.data:
            self.set_header_state(self.data)

    def set_header_state(self, data):
        source = ui(data.source).upper()
        if self.page in ("telemetry", "home"):
            source += "  ·  " + ui(PHASES[data.phase]).upper()
        status(self.kicker, data.phase, source)
        status(self.inspector_state, data.phase, PHASES[data.phase])
        context = "  /  ".join(value for value in (data.circuit, data.car) if value)
        self.context.setText(context or ui("Sesión local"))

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

    def change_theme(self, value):
        self.theme = value
        self.layouts.settings.setValue("theme", value)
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
        self.analysis.set_lanes(value)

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
        compact = self.layouts.density() == "compact"
        closed = self.rail_collapsed or self.width() <= 1050
        width = 58 if closed else (163 if compact else 181)
        if self.rail.width() != width:
            self.rail.setFixedWidth(width)
        self.wordmark.setVisible(not closed)
        self.version_mark.setVisible(not closed)
        self.extra_menu.setToolButtonStyle(Qt.ToolButtonIconOnly if closed else Qt.ToolButtonTextBesideIcon)
        self.extra_menu.setText("" if closed else ui("Más secciones"))
        if self.extra_menu.property("collapsed") != closed:
            self.extra_menu.setProperty("collapsed", closed)
            self.extra_menu.style().unpolish(self.extra_menu)
            self.extra_menu.style().polish(self.extra_menu)
        self.extra_menu.setToolTip(ui("Más secciones"))
        for key, button in self.buttons.items():
            button.setText("" if closed else ui(PAGES[key][0]))

    def change_motion(self, value):
        self.animate = value
        self.layouts.settings.setValue("animate", value)
        self.layouts.settings.sync()
        if not value:
            self.transition.stop()
            self.effect.setOpacity(1)

    def apply_appearance(self):
        density = self.layouts.density()
        compact = density == "compact"
        apply(self, compact, self.look, self.theme, self.text_scale, self.study)
        self.body.setContentsMargins(*( (15, 12, 15, 12) if compact else (26, 21, 26, 18) ))
        self.body.setSpacing(8 if compact else 12)
        self.update_rail()
        self.rail_layout.setSpacing(4 if compact else 7)
        self.extra_menu.setIcon(icon("settings"))
        material = STUDIES[self.study] if self.study else THEMES[self.theme]
        self.view_menu.setText(f"{material.name}  /  {ui('Vista')}")
        with QSignalBlocker(self.lane_action):
            self.lane_action.setChecked(self.lanes)
        self.analysis.set_lanes(self.lanes and self.study != "engineering")
        self.home.hero_row.setStretch(0, 8 if self.study == "atelier" else 10)
        self.home.hero_row.setStretch(1, 12 if self.study == "atelier" else 9)
        for group, current in ((self.workspace_menu, self.layouts.active), (self.density_menu, density), (self.color_menu, self.look),
                               (self.theme_menu, self.theme), (self.scale_menu, self.text_scale)):
            for entry in group.actions():
                entry.setChecked(entry.data() == current)
        for route, button in self.buttons.items():
            button.setIcon(icon(PAGES[route][2], route == self.page))
        self.home.density(compact)
        self.analysis.density(compact)
        self.garage.density(compact)
        self.garage.rebuild()
        for plot in (self.home.track, self.analysis.map, self.analysis.main_plot, *(row[2] for row in self.analysis.small_charts)):
            plot.update()

    def save_layouts(self):
        result = self.layouts.save()
        self.statusBar().showMessage(ui("Disposición guardada." if result else "No se pudo guardar."), 2500)

    def restore_layouts(self):
        self.layouts.reset()
        self.lanes = True
        self.apply_appearance()

    def closeEvent(self, event):
        self._closing = True
        self._refresh_timer.stop()
        self.poll.stop()
        self.layouts.save()
        super().closeEvent(event)

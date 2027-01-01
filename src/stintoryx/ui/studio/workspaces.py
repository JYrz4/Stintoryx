"""Persist density, dock positions and splitter state for each workspace."""
from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtWidgets import QDockWidget

PROFILES = (("Sesión", "session"), ("Análisis", "analysis"))
STATE_VERSION = 1


class Workspaces:
    def __init__(self, window, path):
        self.window = window
        self.settings = QSettings(str(path), QSettings.IniFormat)
        self.docks = {}
        self.splits = {}
        self.active = self.settings.value("workspace", "session")
        if self.active not in {key for _, key in PROFILES}:
            self.active = "session"

    def add(self, key, title, content):
        dock = QDockWidget(title, self.window)
        dock.setObjectName("studio_" + key)
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea | Qt.BottomDockWidgetArea)
        dock.setWidget(content)
        self.window.addDockWidget(self.area(key), dock)
        self.docks[key] = dock
        return dock

    @staticmethod
    def area(key):
        return Qt.BottomDockWidgetArea if key == "competition" else Qt.RightDockWidgetArea

    def density(self):
        default = "compact" if self.active == "analysis" else "comfortable"
        value = self.settings.value(self.active + "/density", default)
        return value if value in ("compact", "comfortable") else default

    def set_density(self, value):
        self.settings.setValue(self.active + "/density", value)
        self.settings.sync()

    def save(self):
        self.settings.setValue("workspace", self.active)
        self.settings.setValue(self.active + "/docks", self.window.saveState(STATE_VERSION))
        for key, splitter in self.splits.items():
            self.settings.setValue(f"{self.active}/{key}", splitter.saveState())
        self.settings.sync()
        return self.settings.status() == QSettings.NoError

    def switch(self, profile):
        if self.active == profile:
            return
        self.save()
        self.active = profile
        self.restore()

    def restore(self):
        value = self.settings.value(self.active + "/docks")
        if not isinstance(value, QByteArray) or not self.window.restoreState(value, STATE_VERSION):
            self.defaults()
        for key, splitter in self.splits.items():
            saved = self.settings.value(f"{self.active}/{key}")
            if not isinstance(saved, QByteArray) or not splitter.restoreState(saved):
                self._reset_split(key, splitter)
        self.settings.setValue("workspace", self.active)
        self.settings.sync()

    def defaults(self):
        for key, dock in self.docks.items():
            dock.setFloating(False)
            self.window.removeDockWidget(dock)
            self.window.addDockWidget(self.area(key), dock)
            dock.hide()
        for key, splitter in self.splits.items():
            self._reset_split(key, splitter)

    def _reset_split(self, key, splitter):
        if key == "telemetry":
            splitter.setSizes([970, 490] if self.active == "analysis" else [1030, 500])
        elif key == "strategy":
            splitter.setSizes([650, 650])
        elif key == "engineer":
            splitter.setSizes([380, 620, 460])
        else:
            splitter.setSizes([450, 950])

    def reset(self):
        self.settings.remove(self.active)
        self.defaults()
        self.save()

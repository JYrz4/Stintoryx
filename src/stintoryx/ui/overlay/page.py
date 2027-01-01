"""Overlay page of the main window: preferences, the driver's authorization and the overlay process's controls.

This process is the only writer of the preferences file and never touches LMU's memory.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from stintoryx.core.paths import USER_DIR
from stintoryx.i18n import current_language
from stintoryx.overlay.config import HISTORY_SECONDS, LIMITS, OverlayConfig, load_config, save_config
from stintoryx.ui.overlay.client import OverlayClient
from stintoryx.ui.overlay.win32 import parse_hotkey
from stintoryx.ui.stintoryx_window import _section
from stintoryx.ui.studio.texts import ui

log = logging.getLogger(__name__)
HEADERS = Path('Support') / 'SharedMemoryInterface'

STYLES = (('Motorsport Premium', 'motorsport_premium'), ('Professional Telemetry', 'pro_telemetry'),
          ('Minimal Pro', 'minimal_pro'))
PROFILES = (('Ligero (recomendado)', 'light'), ('Estándar', 'standard'))
CHANNELS = (('Recibidas por LMU', 'received'), ('Tras los filtros de LMU', 'processed'))
ELEMENTS = (('show_graph', 'Gráfica'), ('show_bars', 'Barras de pedales'), ('show_wheel', 'Volante'),
            ('show_clutch', 'Embrague'), ('show_percentages', 'Porcentajes'), ('show_overlap', 'Zona freno + gas'),
            ('show_bg_texture', 'Textura del fondo'), ('invert_steering', 'Invertir el giro del volante'),
            ('adaptive_refresh', 'Refresco adaptativo'))
STATES = {
    'connected': 'Leyendo tus pedales y tu volante', 'waiting': 'Esperando a que conduzcas en LMU',
    'paused': 'LMU en pausa o en menús', 'stale': 'LMU no publica datos nuevos', 'disconnected': 'Sin señal de LMU',
    'incompatible': 'Datos de LMU no reconocidos: no se leen', 'blocked': 'Lectura de LMU sin autorizar',
}
REASONS = {
    'headers_missing': 'No encuentro los archivos del SDK de LMU. Comprueba la carpeta del juego en Configuración.',
    'abi_headers_changed': 'Esta versión de LMU cambió su SDK y no está comprobada: el overlay no lee nada.',
}
HOTKEY_RESULTS = {'invalid': 'atajo no válido', 'in_use': 'lo usa otro programa'}


class OverlayPage(QScrollArea):
    open_requested = Signal()

    def __init__(self, lmu_folders, parent=None, *, path=None):
        super().__init__(parent)
        self._lmu_folders = lmu_folders
        self._path = Path(path or USER_DIR / 'config' / 'input_overlay.json')
        self.config = load_config(self._path)
        self._visible = self._editing = False
        self._hotkeys = {}
        self._status = None
        self.client = OverlayClient(self)
        self.client.event.connect(self._on_event)
        self.client.stopped.connect(self._on_stopped)
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(400)
        self._save.timeout.connect(self._write)

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)

        box, inner = _section(ui('Ventana sobre el juego'), ui(
            'Una ventana pequeña siempre visible sobre LMU en ventana sin bordes. No recibe clics ni quita el foco '
            'al juego. Funciona en su propio proceso, con prioridad reducida en el perfil Ligero.'))
        row = QHBoxLayout()
        self.power = QPushButton()
        self.power.setObjectName('Primary')
        self.power.clicked.connect(self._toggle_power)
        self.edit = QPushButton()
        self.edit.clicked.connect(lambda: self.client.send({'edit': not self._editing}))
        self.recover = QPushButton(ui('Llevar a la pantalla principal'))
        self.recover.clicked.connect(lambda: self.client.send({'visible': True, 'recover': True}))
        for button in (self.power, self.edit, self.recover):
            row.addWidget(button)
        row.addStretch(1)
        inner.addLayout(row)
        self.state = self._note(inner)
        self.keys = self._note(inner)
        self.problem = self._note(inner)
        lay.addWidget(box)

        box, inner = _section(ui('Lectura de LMU'), ui(
            'Sin tu autorización el overlay muestra una demostración, marcada como DEMO. Con ella lee, solo durante '
            'esta sesión, los pedales y el volante de la memoria compartida de LMU. Nunca escribe en el juego y no '
            'activa el resto de funciones en directo.'))
        self.authorize = QCheckBox(ui('Autorizo leer los pedales y el volante de LMU en esta sesión'))
        self.authorize.toggled.connect(lambda _on: self.client.send({'lmu': self._lmu()}))
        inner.addWidget(self.authorize)
        lay.addWidget(box)

        box, inner = _section(ui('Aspecto'))
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.controls = {}
        self._combo(form, 'Acabado', 'visual_style', STYLES)
        self._combo(form, 'Historial de la gráfica', 'history_seconds', [(f'{s} s', s) for s in HISTORY_SECONDS])
        self._slider(form, 'Opacidad de la ventana', 'window_opacity')
        self._slider(form, 'Oscuridad del fondo', 'bg_alpha')
        inner.addLayout(form)
        grid = QGridLayout()
        grid.setHorizontalSpacing(36)
        grid.setColumnStretch(3, 1)
        for index, (name, title) in enumerate(ELEMENTS):
            check = self.controls[name] = QCheckBox(ui(title))
            check.setChecked(getattr(self.config, name))
            check.toggled.connect(lambda on, name=name: self._change(name, on))
            grid.addWidget(check, index // 3, index % 3)
        inner.addLayout(grid)
        lay.addWidget(box)

        box, inner = _section(ui('Rendimiento, señal y atajos'))
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._combo(form, 'Perfil', 'performance_profile', PROFILES)
        self._combo(form, 'Entradas mostradas', 'channel_mode', CHANNELS)
        for name, title in (('toggle_hotkey', 'Mostrar u ocultar'), ('edit_hotkey', 'Mover y redimensionar')):
            field = self.controls[name] = QLineEdit(getattr(self.config, name))
            field.setMaximumWidth(260)
            field.setAccessibleName(ui(title))
            field.editingFinished.connect(lambda name=name: self._change_hotkey(name))
            form.addRow(ui(title), field)
        inner.addLayout(form)
        self.measured = self._note(inner)
        lay.addWidget(box)

        self.reset = QPushButton(ui('Restaurar ajustes del overlay'))
        self.reset.clicked.connect(self._reset)
        lay.addWidget(self.reset, 0, Qt.AlignLeft)
        lay.addStretch(1)
        self.setWidget(body)
        self._refresh()

    # ---- building blocks
    @staticmethod
    def _note(layout) -> QLabel:
        label = QLabel()
        label.setObjectName('Note')
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def _combo(self, form, title, name, options):
        combo = self.controls[name] = QComboBox()
        for text, value in options:
            combo.addItem(ui(text), value)
        combo.setCurrentIndex(combo.findData(getattr(self.config, name)))
        combo.setMaximumWidth(260)
        combo.setAccessibleName(ui(title))
        combo.currentIndexChanged.connect(lambda _i: self._change(name, combo.currentData()))
        form.addRow(ui(title), combo)

    def _slider(self, form, title, name):
        slider = self.controls[name] = QSlider(Qt.Horizontal)
        slider.setRange(*(round(limit * 100) for limit in LIMITS[name]))
        slider.setValue(round(getattr(self.config, name) * 100))
        slider.setMaximumWidth(260)
        slider.setAccessibleName(ui(title))
        slider.valueChanged.connect(lambda value: self._change(name, value / 100))
        form.addRow(ui(title), slider)

    # ---- preferences
    def _change(self, name, value):
        if getattr(self.config, name) == value:
            return
        setattr(self.config, name, value)
        self._save.start()
        self.client.send({'config': self.config.to_dict()})

    def _change_hotkey(self, name):
        field = self.controls[name]
        spec = field.text().strip()
        other = 'edit_hotkey' if name == 'toggle_hotkey' else 'toggle_hotkey'
        parsed = parse_hotkey(spec)
        if parsed is None or parsed == parse_hotkey(getattr(self.config, other)):
            field.setText(getattr(self.config, name))
            self.problem.setText(ui('Ese atajo no sirve. Usa Ctrl o Alt con una letra, o una tecla de función, '
                                    'distinto del otro.'
                                    ''))
            self.problem.show()
            return
        self._change(name, spec)
        self._refresh()

    def _reset(self):
        self.config = OverlayConfig()
        for name, control in self.controls.items():
            value = getattr(self.config, name)
            control.blockSignals(True)
            if isinstance(control, QCheckBox):
                control.setChecked(value)
            elif isinstance(control, QComboBox):
                control.setCurrentIndex(control.findData(value))
            elif isinstance(control, QSlider):
                control.setValue(round(value * 100))
            else:
                control.setText(value)
            control.blockSignals(False)
        self._save.start()
        self.client.send({'config': self.config.to_dict()})
        self._refresh()

    def _write(self):
        try:
            save_config(self.config, self._path)
        except OSError as exc:
            log.warning('overlay preferences not saved: %s', type(exc).__name__)
            self.problem.setText(ui('No se pudieron guardar los ajustes del overlay.'))
            self.problem.show()

    # ---- overlay process
    def _lmu(self) -> dict | None:
        """What the overlay process needs to read LMU; None without the driver's authorization."""
        if not self.authorize.isChecked():
            return None
        root = self._lmu_folders.install().root
        return {'headers': str(Path(root) / HEADERS) if root else None}

    def _toggle_power(self):
        if self.client.running:
            self.client.stop()
            return
        self._hotkeys, self._status = {}, None
        self.client.start({'language': current_language(), 'config': self.config.to_dict(), 'lmu': self._lmu(),
                           'watch': self.isVisible(), 'visible': True})
        self._refresh()

    def _on_event(self, event):
        if isinstance(event.get('geometry'), list) and len(event['geometry']) == 4:
            values = dict(zip(('x', 'y', 'width', 'height'), event['geometry']))
            self.config = OverlayConfig.from_dict({**self.config.to_dict(), **values})
            self._save.start()
        if 'visible' in event:
            self._visible = event['visible'] is True
        if 'edit' in event:
            self._editing = event['edit'] is True
        if isinstance(event.get('hotkeys'), dict):
            self._hotkeys = event['hotkeys']
        if isinstance(event.get('status'), dict):
            self._status = event['status']
        if event.get('open_panel'):
            self.open_requested.emit()
        if isinstance(event.get('diagnostics'), dict):
            self.measured.setText(ui('Medido: {fps} imágenes/s · dibujo {paint_ms} ms (p95 {paint_p95_ms}) · '
                                     'señal {source_hz} Hz').format_map(_Known(event['diagnostics'])))
            return
        self._refresh()

    def _on_stopped(self, unexpected):
        self._visible = self._editing = False
        self._status = None
        self._refresh()
        if unexpected:
            self.problem.setText(ui('El overlay se cerró por un error. Puedes activarlo de nuevo.'))
            self.problem.show()

    def _refresh(self):
        running = self.client.running
        self.power.setText(ui('Desactivar overlay' if running else 'Activar overlay'))
        self.edit.setText(ui('Bloquear para conducir' if self._editing else 'Mover y redimensionar'))
        self.edit.setEnabled(running)
        self.recover.setEnabled(running)
        self.state.setText(self._state_text(running))
        self.keys.setText(ui('Atajos con el overlay activado: {toggle} muestra u oculta, {edit} mueve y redimensiona.',
                             toggle=self.config.toggle_hotkey, edit=self.config.edit_hotkey))
        failed = [f'{getattr(self.config, name)}: {ui(HOTKEY_RESULTS[result])}'
                  for name, result in self._hotkeys.items()
                  if running and name in ('toggle_hotkey', 'edit_hotkey') and result in HOTKEY_RESULTS]
        self.problem.setText(' · '.join(failed))
        self.problem.setVisible(bool(failed))
        self.measured.setVisible(running and self._visible)

    def _state_text(self, running) -> str:
        if not running:
            return ui('Desactivado: no consume nada.')
        if not self._visible:
            return ui('Activado y oculto: sin captura ni dibujo.')
        if self._status is None:
            return ui('Iniciando…')
        if self._status.get('origin') == 'demo':
            return ui('Demostración: no son tus pedales.')
        return ui(REASONS.get(self._status.get('reason')) or STATES.get(self._status.get('state'), 'Sin señal de LMU'))

    def showEvent(self, event):
        super().showEvent(event)
        self.client.send({'watch': True})

    def hideEvent(self, event):
        super().hideEvent(event)
        self.client.send({'watch': False})

    def shutdown(self):
        """Stop the overlay and leave the preferences on disk."""
        self.client.stop()
        if self._save.isActive():
            self._save.stop()
            self._write()


class _Known(dict):
    def __missing__(self, key):
        return '—'

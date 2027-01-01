"""The conversation of the engineer's station: what the driver says and what the engineer answers, kept in sight."""
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from stintoryx.ui.widgets.engineer_cycle_texts import text as cycle_text

from .evidence import Lines, Tag, clear, read
from .parts import action, glass_menu, label, menu_button, scroll
from .surface import Pane
from .texts import ui

KEPT = 40                        # turns on screen; the engine keeps its own context
STARTERS = (("El coche subvira en la entrada de las curvas lentas", False), ("¿Qué toca ahora?", True),
            ("¿Cómo fue la última prueba?", True))


class Composer(QPlainTextEdit):
    """Enter sends, Shift+Enter starts a new line."""
    sent = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Composer")
        self.setTabChangesFocus(True)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * 3 + 22)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.sent.emit()
        else:
            super().keyPressEvent(event)


class Turn(QWidget):
    """One exchange. What the model words goes in its own frame, apart from what the engine states."""

    def __init__(self, question=""):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.setSpacing(8)
        self.hidden = ()                                   # lines of the answer this page already does by itself; None: all
        if question:
            bubble = QFrame()
            bubble.setObjectName("Said")
            inside = QHBoxLayout(bubble)
            inside.setContentsMargins(14, 9, 14, 9)
            words = QLabel(question)
            words.setTextFormat(Qt.PlainText)
            words.setWordWrap(len(question) > 44)         # a short remark keeps its own width
            words.setTextInteractionFlags(Qt.TextSelectableByMouse)
            inside.addWidget(words)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(bubble, 5 if len(question) > 44 else 0)
            lay.addLayout(row)
        self.lines, self.noted = Lines(), Lines()
        self.model = QFrame()
        self.model.setObjectName("Model")
        inside = QVBoxLayout(self.model)
        inside.setContentsMargins(12, 6, 12, 10)
        self.worded = Lines()
        inside.addWidget(Tag("model"))
        inside.addWidget(self.worded)
        self.model.hide()
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.source = label("", "Small", True)
        for part in (self.lines, self.noted, self.model):
            lay.addWidget(part)
        lay.addLayout(self.buttons)
        lay.addWidget(self.source)
        self.offers, self.link = [], None

    def answer(self, words, source="", hidden=()):
        words, _, model = words.partition("\n\n")
        self.lines.fill([read(line) for line in words.split("\n") if hidden is not None and line not in hidden])
        self.worded.fill([read(line) for line in model.split("\n")])
        self.model.setVisible(bool(model.strip()))
        self.source.setText(source)
        self.source.setVisible(bool(source))

    def offer(self, offers=None, link=None):
        """What can be done from this answer: (name, callback) pairs, and where its data is."""
        self.offers = self.offers if offers is None else offers
        self.link = link or self.link
        clear(self.buttons)
        for name, callback in (*self.offers, *([self.link] if self.link else [])):
            self.buttons.addWidget(action(name, callback))
        self.buttons.addStretch()

    def repaint_kinds(self):
        for lines in (self.lines, self.noted, self.worded):
            lines.fill(lines.rows or [], force=True)


class Talk(Pane):
    sent = Signal(str)

    def __init__(self, cycle):
        super().__init__(pad=20, gap=10)
        self.cycle = cycle
        head = QHBoxLayout()
        head.addWidget(label("Conversación", "CardTitle"))
        head.addStretch()
        self.models = menu_button("Modelo local")
        self.models.menu().aboutToShow.connect(self.fill_models)
        head.addWidget(self.models)
        self.lay.addLayout(head)
        self.model_note = label("", "Small", True)
        self.model_note.hide()
        self.lay.addWidget(self.model_note)
        self.turns = []
        body = QWidget()
        body.setObjectName("StintoryxScrollContent")
        self.list = QVBoxLayout(body)
        self.list.setContentsMargins(0, 0, 10, 0)
        self.list.setSpacing(6)
        self.welcome = QWidget()
        lines = QVBoxLayout(self.welcome)
        lines.setContentsMargins(0, 6, 0, 0)
        lines.setSpacing(8)
        lines.addWidget(label("¿Qué notas en el coche?", "StateTitle", True))
        lines.addWidget(label("Cuéntalo con tus palabras: qué hace, en qué fase de la curva y cuándo. No hace falta rellenar nada "
                              "antes. También puedes preguntar por tus vueltas, tus pruebas o lo que falta por preparar.",
                              "Caption", True))
        for words, asks in STARTERS:
            lines.addWidget(action(words, lambda _=False, words=words, asks=asks: self.start(ui(words), asks)), 0, Qt.AlignLeft)
        self.list.addWidget(self.welcome)
        self.list.addStretch(1)
        self.area = scroll(body)
        self.area.viewport().setObjectName("StintoryxScrollViewport")
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.verticalScrollBar().rangeChanged.connect(self.to_end)
        self.follow = False
        self.lay.addWidget(self.area, 1)
        self.open = QWidget()
        box = QVBoxLayout(self.open)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.ask = label("", "Ask", True)
        box.addWidget(self.ask)
        self.replies = QHBoxLayout()
        self.replies.setSpacing(6)
        box.addLayout(self.replies)
        self.lay.addWidget(self.open)
        self.asked = None
        row = QHBoxLayout()
        row.setSpacing(10)
        self.box = Composer()
        self.box.setAccessibleName(ui("Mensaje para el ingeniero"))
        self.box.sent.connect(self.send)
        self.send_button = action("Enviar", self.send, "Primary")
        self.stop_button = action("Detener", cycle._cancel)
        buttons = QVBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.send_button)
        row.addWidget(self.box, 1)
        row.addLayout(buttons)
        self.lay.addLayout(row)
        cycle._lister.finished.connect(lambda *_: self.show_models())
        cycle._lister.failed.connect(lambda *_: self.show_models())
        self.show_models()
        self.question(None)

    # -- turns
    def start(self, words, asks):
        if asks:
            self.sent.emit(words)
        else:                                              # an example to adapt: it is not what this driver feels
            self.box.setPlainText(words)
            self.box.selectAll()
            self.box.setFocus()

    def send(self):
        words = self.box.toPlainText().strip()
        if words:
            self.box.clear()
            self.sent.emit(words)

    def add(self, question=""):
        self.welcome.hide()
        turn = Turn(question)
        self.turns.append(turn)
        self.list.insertWidget(self.list.count() - 1, turn)
        while len(self.turns) > KEPT:
            old = self.turns.pop(0)
            self.list.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.follow = True
        QTimer.singleShot(0, self, self.to_end)
        return turn

    def to_end(self, *_):
        bar = self.area.verticalScrollBar()
        if self.follow:
            last = self.turns[-1] if self.turns else None
            # an answer longer than the view is read from its beginning
            bar.setValue(min(bar.maximum(), last.y()) if last else bar.maximum())

    def wheelEvent(self, event):
        self.follow = False
        super().wheelEvent(event)

    # -- the open question
    def question(self, words, replies=(), undo=None):
        key = (words, tuple(name for name, _ in replies), undo is not None)
        if key == self.asked:
            return
        self.asked = key
        self.ask.setText(words or "")
        self.ask.setVisible(bool(words))
        clear(self.replies)
        for name, callback in replies:
            self.replies.addWidget(action(name, callback))
        if undo:
            self.replies.addWidget(action("Cambiar mi última respuesta", undo))
        self.replies.addStretch()
        self.open.setVisible(bool(words or undo))
        self.box.setPlaceholderText(ui("Responde, o cuéntame otra cosa") if words
                                    else ui("Cuéntame qué notas o pregunta lo que necesites"))

    # -- the optional local model
    def show_models(self):
        state = self.cycle._ai_state.text().partition(": ")[2]
        self.models.setText(ui("Modelo local activo") if self.cycle._btn_off.isEnabled() else ui("Sin modelo local"))
        self.models.setToolTip(state)
        note = self.cycle._ai_note.text()
        self.model_note.setText(note)
        self.model_note.setVisible(bool(note))

    def fill_models(self):
        menu = glass_menu(self.models.menu())
        menu.clear()
        menu.addAction(self.cycle._ai_state.text()).setEnabled(False)
        menu.addSeparator()
        combo = self.cycle._models
        for index in range(combo.count()):
            menu.addAction(ui("Usar {model}", model=combo.itemText(index)),
                           lambda _=False, model=combo.itemText(index): self.use(model))
        menu.addAction(cycle_text("ai.find"), self.find)
        if self.cycle._btn_off.isEnabled():
            menu.addAction(ui("Responder sin modelo"), lambda: self.use(None))

    def find(self):
        self.cycle.find_models()
        self.show_models()

    def use(self, model):
        self.cycle.set_model(model)
        self.cycle._ai_note.setText("")
        self.show_models()

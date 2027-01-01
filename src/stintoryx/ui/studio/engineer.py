"""The race engineer's station: the conversation, the situation of the car and the trial, on one page.

Nothing is reasoned here. Every reading, hypothesis, recommendation, trial and result comes from the engineer's own
panels (`bridge.engineer()`), which keep their detailed pages; this page joins them and shows what each statement is worth.
"""
from pathlib import Path
import re

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QBoxLayout, QGridLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QSplitter, QStackedWidget, QVBoxLayout,
                               QWidget)

from stintoryx.engineering import engineer_cycle, race_engineer_session as ses
from stintoryx.ui.widgets.engineer_cycle_panel import line_text
from stintoryx.ui.widgets.engineer_cycle_texts import candidate_text, text as cycle_text
from stintoryx.ui.widgets.engineer_v3_texts import text as v3_text
from stintoryx.ui.widgets.race_coach_texts import text as coach_text

from .evidence import Lines, bound, clear, quiet, read, read_all
from .home import Row, day
from .pages import picker
from .parts import action, glass_menu, label, menu_button, scroll
from .surface import Pane, Segments
from .talk import Talk
from .texts import ui

AREAS = ("talk", "situation", "trial", "memory")
WIDEST = 2600                    # an ultrawide screen gets margins, not lines too long to read
RECORDS = 6                      # closed trials that still say something about the open problems
# Quick replies the session's own reader understands, per open question.
PHASES = {"es": ("En la entrada", "En el apoyo", "En la salida"), "en": ("On entry", "Mid-corner", "On exit")}
DOMINATES = {"es": ("Domina el subviraje", "Domina el sobreviraje"), "en": ("Understeer dominates", "Oversteer dominates")}
# What to do next, in this page's own terms: the engine's sentences name buttons of the detailed page.
NEXT = {
    "no_setup": ("Cuéntame qué hace el coche. Con tu reglaje Base podré proponer cambios.", "Elegir reglaje Base"),
    "no_driver": ("Escribe tu nombre de piloto para guardar los ensayos.", "Escribir el nombre"),
    "no_words": ("Cuéntame qué hace el coche y en qué fase de la curva.", "Contarlo"),
    "no_remark": ("No reconozco ningún comportamiento en lo que has contado. Dilo de otra forma.", "Corregirlo"),
    "questions_open": ("Queda una pregunta abierta sobre lo que notas.", "Responder"),
    "identity": ("Nombras otro coche o circuito que los de la Base. Corrígelo o cambia la Base.", "Corregirlo"),
    "no_options": ("Ningún ajuste de esta Base responde a lo que notas, o falta saber la fase.", "Ver las hipótesis"),
    "choose": ("Elige la recomendación que quieras comprobar.", "Ver recomendaciones"),
    "plan": ("Elige la recomendación que quieras comprobar.", "Ver recomendaciones"),
    "drive": ("Conduce el ensayo preparado y cuenta cómo ha ido.", "Ver el ensayo"),
    "base_changed": ("Hay un ensayo pendiente con otra Base.", "Ver el ensayo"),
}
# Answers of the engine that send to a page this one replaces.
HERE = {"a.v4_report_fill": "Lo he puesto como tu sensación en B. Revísala en el ensayo antes de comparar.",
        "a.v4_none": "Cuéntame antes qué hace el coche."}
# The settings the engineer may touch, as a driver calls them; the name in the file stays beside it.
SETTINGS = {"AntilockBrakeSystemMapSetting": "ABS", "BrakeMigrationSetting": "Migración de frenada",
            "BrakePressureSetting": "Presión de frenos", "DiffPreloadSetting": "Precarga del diferencial",
            "EngineBrakingMapSetting": "Freno motor", "FWSetting": "Alerón delantero", "RWSetting": "Alerón trasero",
            "FrontAntiSwaySetting": "Estabilizadora delantera", "RearAntiSwaySetting": "Estabilizadora trasera",
            "RearBrakeSetting": "Reparto de frenada", "TractionControlMapSetting": "Control de tracción"}


class Problem(Row):
    """A problem of the car, by what is known of it."""

    def __init__(self, title, note, callback, glyph, on=False):
        super().__init__(title, note, "", callback, glyph)
        self.setProperty("on", on)


def heading(title, lay, role="CardTitle"):
    widget = label(title, role)
    lay.addWidget(widget)
    return widget


class Station(QWidget):
    def __init__(self, bridge, navigate, study):
        super().__init__()
        self.bridge, self.navigate, self.study = bridge, navigate, study
        self.cycle, self.ses, self.v3 = bridge.engineer()
        self.data = self.stamp = self.step = self.turn = self.mode = None
        self.chosen, self.withdrawn, self.linked_for, self.editing = 0, [], None, None
        self.who = self.tried = None
        self.judged = set()                      # what the driver has said of the trial under way
        self.confirm = self.memory_key = None    # the note one more click forgets; what the memory shows
        self.area = {"s": "talk", "m": "situation", "l": "trial"}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addLayout(self._build_top())
        self.split = QSplitter(Qt.Horizontal)
        self.split.setObjectName("engineerSplit")
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(14)
        self.talk = Talk(self.cycle)
        self.talk.sent.connect(self.say)
        self.talk.setMinimumWidth(360)
        self.situation = self._column(self._build_situation())
        self.trial = self._column(self._build_trial())
        self.memory = self._column(self._build_memory())
        self.right = QStackedWidget()
        self.right.addWidget(self.trial)
        self.right.addWidget(self.memory)
        for part in (self.situation, self.talk, self.right):
            self.split.addWidget(part)
        for index, stretch in enumerate((3, 5, 4)):
            self.split.setStretchFactor(index, stretch)
        root.addWidget(self.split, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.sync)
        self.ses.changed.connect(self.later)
        self.v3.evaluated.connect(self.later)
        self.cycle.answered.connect(self.answered)
        self.cycle.said.connect(self.told)
        self.arrange()

    # -- construction
    @staticmethod
    def _column(body):
        area = scroll(body)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setMinimumWidth(300)
        return area

    @staticmethod
    def _stack(*panes):
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        for pane in panes:
            lay.addWidget(pane)
        lay.addStretch(1)
        return body

    def _build_top(self):
        self.top = QBoxLayout(QBoxLayout.LeftToRight)
        self.top.setSpacing(12)
        step, ways = QHBoxLayout(), QHBoxLayout()
        step.setSpacing(12)
        ways.setSpacing(12)
        self.next_text = label("", "RowTitle", True)
        self.next_button = action("", self.take_step)
        self.switch = Segments()
        self.tabs = {}
        for index, (key, name) in enumerate(zip(AREAS, ("Conversación", "Situación", "Ensayo", "Memoria"))):
            self.tabs[key] = self.switch.add(action(name, lambda _=False, key=key: self.show_area(key)), index)
        self.tools = menu_button("Herramientas")
        menu = glass_menu(self.tools.menu())
        for name, page in (("Sesión guiada paso a paso", "session"), ("Diagnóstico de la grabación", "diagnosis"),
                           ("Memoria y perfil", "memory"), ("Diario", "diary"), ("Carrera", "race")):
            menu.addAction(ui(name), lambda _=False, page=page: self.bridge.open_engineer(page))
        menu.addAction(ui("Banco de pruebas"), self.bridge.open_advanced)
        step.addWidget(self.next_text, 1)
        step.addWidget(self.next_button)
        ways.addWidget(self.switch)
        ways.addStretch()
        ways.addWidget(self.tools)
        self.top.addLayout(step, 1)
        self.top.addLayout(ways)
        return self.top

    def _build_situation(self):
        problems = Pane(pad=16, gap=6)
        heading("Problemas", problems.lay)
        self.groups = QVBoxLayout()
        self.groups.setSpacing(2)
        problems.lay.addLayout(self.groups)
        self.edit = QWidget()
        box = QVBoxLayout(self.edit)
        box.setContentsMargins(0, 4, 0, 0)
        box.addWidget(label("Lo que has contado, una sensación por línea", "Caption", True))
        self.words = QPlainTextEdit()
        self.words.setTabChangesFocus(True)
        self.words.setFixedHeight(120)
        self.words.setAccessibleName(ui("Lo que has contado"))
        box.addWidget(self.words)
        row = QHBoxLayout()
        row.addWidget(action("Guardar", self.save_words, "Primary"))
        row.addWidget(action("Cancelar", lambda: self.open_words(False)))
        row.addStretch()
        box.addLayout(row)
        self.edit.hide()
        problems.lay.addWidget(self.edit)
        self.edit_row = QWidget()
        row = QHBoxLayout(self.edit_row)
        row.setContentsMargins(0, 4, 0, 0)
        self.fix_button = action("Corregir lo que dije", lambda: self.open_words(True))
        row.addWidget(self.fix_button)
        row.addStretch()
        problems.lay.addWidget(self.edit_row)

        context = Pane(pad=16, gap=8)
        heading("Contexto", context.lay)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.driver, self.conditions = QLineEdit(), QLineEdit()
        for field, source in ((self.driver, self.ses._driver), (self.conditions, self.ses._conditions)):
            field.setMaxLength(source.maxLength())
            field.setAccessibleName(source.accessibleName())
            field.editingFinished.connect(lambda field=field, source=source: self.write(field, source))
        self.conditions.setPlaceholderText(self.ses._conditions.placeholderText())
        self.driver.setPlaceholderText(ui("Tu nombre"))
        self.base = action("Elegir", self.bridge.choose_setup)
        self.recording = bound(self.ses._recording, picker("Grabación"))
        self.objective = bound(self.ses._objective, picker("Objetivo"))
        for line, (name, field) in enumerate((("Piloto", self.driver), ("Base", self.base), ("Grabación", self.recording),
                                              ("Objetivo", self.objective), ("Condiciones", self.conditions))):
            grid.addWidget(label(name, "Caption"), line, 0)
            grid.addWidget(field, line, 1)
        context.lay.addLayout(grid)
        self.context_note = label("", "Small", True)
        context.lay.addWidget(self.context_note)

        evidence = Pane(pad=16, gap=8)
        heading("Evidencia de la grabación", evidence.lay)
        self.evidence = Lines()
        evidence.lay.addWidget(self.evidence)
        return self._stack(problems, context, evidence)

    def _build_trial(self):
        self.pending_pane = Pane(pad=16, gap=8)
        lay = self.pending_pane.lay
        heading("Ensayo en marcha", lay)
        self.plan = Lines()
        lay.addWidget(self.plan)
        self.resume_button = action("", lambda: self.bridge.resume_test(self.cycle._resume_record), "Primary")
        lay.addWidget(self.resume_button, 0, Qt.AlignLeft)
        self.result_box = QWidget()
        box = QVBoxLayout(self.result_box)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(8)
        heading("Comparar tus tandas", box, "RowTitle")
        box.addWidget(label("A con la Base, B con el cambio y A2 otra vez con la Base.", "Small", True))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.legs = {}
        for line, leg in enumerate(("A", "B", "A2")):
            self.legs[leg] = bound(self.v3._legs[leg], picker(leg))
            self.legs[leg].setAccessibleName(ui("Tanda {leg}", leg=leg))
            grid.addWidget(label(leg, "Figure"), line, 0)
            grid.addWidget(self.legs[leg], line, 1)
        self.leg_feel = bound(self.v3._feel, picker("Tu sensación en B frente a A"))
        grid.addWidget(label("En B", "Caption"), 3, 0)
        grid.addWidget(self.leg_feel, 3, 1)
        box.addLayout(grid)
        row = QHBoxLayout()
        self.evaluate_button = action("Comparar", self.evaluate)
        self.rows_button = action("Leer el historial del Entrenador", lambda: self.navigate("coach"))
        row.addWidget(self.evaluate_button)
        row.addWidget(self.rows_button)
        row.addStretch()
        box.addLayout(row)
        self.reading = Lines()
        box.addWidget(self.reading)
        heading("Tu resultado", box, "RowTitle")
        self.outcome = [bound(source, picker(name)) for source, name in (
            (self.ses._applied, "Qué aplicaste"), (self.ses._verdict, "Resultado"), (self.ses._decision, "Decisión"))]
        for field, name in zip(self.outcome[1:], ("Cómo fue", "Qué harás")):
            field.setPlaceholderText(ui(name))             # never answered for the driver
            field.activated.connect(lambda _, field=field: (self.judged.add(field), self.later()))
        for field in self.outcome:
            box.addWidget(field)
        self.notes = QLineEdit()
        self.notes.setMaxLength(self.ses._notes.maxLength())
        self.notes.setPlaceholderText(self.ses._notes.placeholderText())
        self.notes.setAccessibleName(ui("Qué notaste en el ensayo"))
        self.notes.editingFinished.connect(lambda: self.write(self.notes, self.ses._notes))
        box.addWidget(self.notes)
        self.keep_button = action("Guardar resultado", self.keep, "Primary")
        box.addWidget(self.keep_button, 0, Qt.AlignLeft)
        lay.addWidget(self.result_box)
        self.trial_note = label("", "Small", True)
        lay.addWidget(self.trial_note)

        self.hypothesis_pane = Pane(pad=16, gap=8)
        heading("Hipótesis", self.hypothesis_pane.lay)
        self.about = label("", "RowTitle", True)
        self.hypothesis_pane.lay.addWidget(self.about)
        self.hypotheses = Lines()
        self.hypothesis_pane.lay.addWidget(self.hypotheses)

        self.advice_pane = Pane(pad=16, gap=6)
        heading("Recomendaciones de reglaje", self.advice_pane.lay)
        self.advice = QVBoxLayout()
        self.advice.setSpacing(2)
        self.advice_pane.lay.addLayout(self.advice)
        self.detail = Lines()
        self.advice_pane.lay.addWidget(self.detail)
        row = QHBoxLayout()
        self.length = bound(self.v3._kind, picker("Duración del ensayo"))
        self.prepare_button = action("Preparar ensayo", self.prepare, "Primary")
        self.garage_button = action("Ver en Garaje", self.open_garage)
        row.addWidget(self.prepare_button)
        row.addWidget(self.garage_button)
        row.addStretch()
        self.advice_pane.lay.addWidget(self.length)
        self.advice_pane.lay.addLayout(row)

        self.last_pane = Pane(pad=16, gap=8)
        heading("Último resultado", self.last_pane.lay)
        self.last = Lines()
        self.last_pane.lay.addWidget(self.last)
        return self._stack(self.pending_pane, self.hypothesis_pane, self.advice_pane, self.last_pane)

    def _build_memory(self):
        tests = Pane(pad=16, gap=8)
        heading("Ensayos con este coche y circuito", tests.lay)
        self.tests = Lines()
        tests.lay.addWidget(self.tests)
        learnt = Pane(pad=16, gap=8)
        heading("Lo aprendido", learnt.lay)
        self.lessons = Lines()
        learnt.lay.addWidget(self.lessons)
        notes = Pane(pad=16, gap=8)
        heading("Lo que recuerdo de ti", notes.lay)
        self.remembered = QVBoxLayout()
        self.remembered.setSpacing(6)
        notes.lay.addLayout(self.remembered)
        row = QHBoxLayout()
        self.new_note = QLineEdit()
        self.new_note.setMaxLength(300)
        self.new_note.setPlaceholderText(ui("Algo que deba recordar"))
        self.new_note.setAccessibleName(ui("Algo que deba recordar"))
        self.new_note.returnPressed.connect(self.add_note)
        row.addWidget(self.new_note, 1)
        row.addWidget(action("Añadir", self.add_note))
        notes.lay.addLayout(row)
        self.memory_note = label("", "Small", True)
        notes.lay.addWidget(self.memory_note)
        row = QHBoxLayout()
        row.addWidget(action("Perfil y memoria completa", lambda: self.bridge.open_engineer("memory")))
        row.addStretch()
        notes.lay.addLayout(row)
        return self._stack(tests, learnt, notes)

    # -- layout
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        width = min(self.width(), WIDEST)
        self.split.setMaximumWidth(WIDEST)
        mode = "s" if width < 900 else "m" if width < 1290 else "l"
        if mode == self.mode:
            return
        self.mode = mode
        self.top.setDirection(QBoxLayout.TopToBottom if mode == "s" else QBoxLayout.LeftToRight)
        for key in AREAS:
            self.tabs[key].setVisible(mode == "s" or key not in (("talk",) if mode == "m" else ("talk", "situation")))
        self.show_area(self.area[mode])

    def show_area(self, key):
        shown = {"s": (key,), "m": ("talk", key), "l": ("situation", "talk", key)}[self.mode]
        self.area[self.mode] = key
        self.tabs[key].setChecked(True)
        self.talk.setVisible("talk" in shown)
        self.situation.setVisible("situation" in shown)
        self.right.setVisible(bool({"trial", "memory"} & set(shown)))
        if key in ("trial", "memory"):
            self.right.setCurrentWidget(self.trial if key == "trial" else self.memory)
        sizes = self.split.sizes()
        if any(part.isVisibleTo(self.split) and size < 200 for part, size in zip((self.situation, self.talk, self.right), sizes)):
            self.split.setSizes([380, 620, 460])
        self.switch.update()

    def reach(self, key):
        """Show an area wherever this width puts it."""
        if not (self.mode == "l" and key in ("talk", "situation")) and not (self.mode == "m" and key == "talk"):
            self.show_area(key)

    def reveal(self, step):
        """A step of the engineer's cycle asked for from elsewhere."""
        self.sync()
        area = {"prepare": "situation", "diagnose": "talk", "remember": "memory"}.get(step, "trial" if step else None)
        if area:
            self.reach(area)
        if step == "diagnose":
            self.talk.box.setFocus()

    def density(self, compact):
        for turn in self.talk.turns:
            turn.repaint_kinds()
        for lines in (self.evidence, self.plan, self.reading, self.hypotheses, self.detail, self.last, self.tests, self.lessons):
            lines.fill(lines.rows or [], force=True)
        for stack in (self.situation, self.trial, self.memory):
            stack.widget().layout().setSpacing(8 if compact else 12)
        self.later()

    def showEvent(self, event):
        super().showEvent(event)
        self.later()

    def refresh(self, data):
        self.data = data
        self.later()

    def later(self):
        if self.isVisible():
            self.timer.start(0)

    # -- the conversation
    def say(self, words):
        """One message: an answer to the open question, or something for the engineer, which also keeps what it reveals."""
        if self._replied(words):
            return
        before = self._read_items()
        self.turn = turn = self.talk.add(words)
        reply = self.cycle.ask(words)
        turn.hidden = {line_text(line) for line in (reply or {}).get("lines", ()) if line["key"] in ("to_session", "to_session_no_base")}
        self.answered()
        self._take(words, reply or {}, turn, before)
        self.sync()

    def _replied(self, words):
        """Short words with no remark of their own complete the question that was open."""
        ask, parsed = self.ses._ask, self.ses.parsed
        setup = self.ses._setup()
        track = setup.track_identity[0] if setup else None
        if not ask or not self._live() or "?" in words or len(words) > 300:
            return False
        own = ses.parse_sensations(words, track)
        dominates = ask["code"].startswith("contradiction")
        if not dominates and (own["items"] or own["positives"] or len(words.split()) > 8):
            return False
        if dominates and not re.search(r"\b(domina|dominates?)\b", words, re.I):
            return False
        try:
            ses.answer(parsed, ask, words, track)
        except ValueError:
            return False
        turn = self.talk.add(words)
        self.ses._status.setText("")
        self.ses._reply.setText(words)
        self.ses.answer_question()
        if self.ses._status.text():                        # refused by the session's own check: it says why
            turn.answer(self.ses._status.text())
        else:
            self.sync()
            turn.noted.fill([("said", ui("Anotado: {what}.", what=self.ses._item_label(item))) for item in self._live()])
        return True

    def _take(self, words, reply, turn, before):
        """What the message says of the car joins the description; questions never do by themselves."""
        said = reply.get("words") or ""
        if said and said.endswith(words[:300].strip()):
            if "?" in words:
                turn.offer([(ui("Anotar como sensación"), lambda: self._note(said if before is None else words, turn))])
            elif self._pending():
                turn.noted.fill([(None, ui("Hay un ensayo en marcha. ¿Esto es de ese ensayo o es otro problema?"))])
                turn.offer([(ui("Es del ensayo"), lambda: self._note_result(words, turn)),
                            (ui("Es otro problema"), lambda: self._note(words, turn))])
            else:
                self._note(words, turn)
            return
        gone = self._denied(words)
        if gone:
            if reply.get("intent") == "unknown":           # the station did understand it
                turn.hidden = None
                self.answered()
            turn.noted.fill([(None, ui("Entiendo que esto ya no es así: {what}. ¿Lo retiro?",
                                       what="; ".join(self.ses._item_label(item) for item in gone)))])
            turn.offer([(ui("Retirarlo"), lambda: self._withdraw_all(gone, turn)),
                        (ui("Corregir lo que dije"), lambda: self.open_words(True))])

    def _denied(self, words):
        """Live remarks that a plain sentence says are no longer so ("ya no subvira")."""
        if "?" in words:
            return []
        setup = self.ses._setup()
        fine = {p["area"] for p in ses.parse_sensations(words, setup.track_identity[0] if setup else None)["positives"]}
        return [item for item in self._live() if engineer_cycle.AREA.get(item["symptom"]) in fine]

    def _note(self, words, turn=None):
        """Adds a remark to the description and reads it again; the answers already given stay with their remarks."""
        s = self.ses
        old = "" if s._feel.toPlainText() == s._planned_words else s._feel.toPlainText().strip()
        new = f"{old}\n{words.strip()}" if old else words.strip()
        if len(new) > ses.MAX_SENSATION_CHARS:
            if turn:
                turn.noted.fill([(None, ui("La descripción ya es muy larga. Quita algo en «Corregir lo que dije» y repítelo."))])
            return False
        count = len(s.parsed["items"]) if old and self._is_read() else 0
        answers, superseded = (list(s._answers), list(s._superseded)) if old and self._is_read() else ([], [])
        s._feel.setPlainText(new)
        s._answers, s._superseded = answers, superseded
        s.interpret()
        self.sync()
        if turn:
            fresh = range(count, len(s.parsed["items"])) or range(len(s.parsed["items"]))
            turn.offer([])
            turn.noted.fill(self._first_look(fresh))
            self.chosen = next((i for i in fresh if not s.parsed["items"][i].get("dominated")), self.chosen)
            self.sync()
        return True

    def _first_look(self, indexes):
        """Where to look first for what was just noted: a starting point, never a cause."""
        items = self.ses.parsed["items"]
        looks = [self._diagnosis(index) for index in indexes if not items[index].get("dominated")]
        return list(dict.fromkeys(self._category(found) for found in looks if found and found["category"] != "insufficient"))

    @staticmethod
    def _category(found):
        return "na" if found["category"] == "insufficient" else "hypothesis", quiet(v3_text(f"cat.{found['category']}"))

    def _note_result(self, words, turn):
        notes = " ".join(part for part in (self.ses._notes.text().strip(), words) if part)
        if len(notes) > self.ses._notes.maxLength():
            turn.noted.fill([(None, ui("Las notas del ensayo ya están llenas. Acórtalas en el ensayo."))])
            return
        self.ses._notes.setText(notes)
        turn.offer([])
        turn.noted.fill([("said", ui("Anotado en el ensayo. Falta tu resultado y tu decisión."))])
        self.reach("trial")
        self.sync()

    def answered(self):
        turn = self.turn
        if turn is None:
            return
        c = self.cycle
        source = c._source.text() if c._btn_off.isEnabled() else ui("Responde Stintoryx, sin modelo de IA.")
        words = c._answer.text()
        for key, own in HERE.items():
            words = words.replace(cycle_text(key), ui(own))
        turn.answer(words, "" if c._source.isHidden() else source, turn.hidden)
        if not c._btn_go.isHidden() and (c._link is not None or c._answer_page not in (None, "session")):
            link, page = c._link, c._answer_page
            turn.offer(link=(c._btn_go.text(), lambda: self.bridge.open_link(link) if link is not None
                             else c.page_requested.emit(page, "")))
        self.talk.stop_button.setVisible(not c._btn_cancel.isHidden())

    def told(self, message):
        self.turn = None
        self.talk.add().answer(message)

    # -- what the driver said
    def _is_read(self):
        s = self.ses
        return s._read_words is not None and s._feel.toPlainText() == s._read_words

    def _read_items(self):
        return list(self.ses.parsed["items"]) if self._is_read() else None

    def _live(self):
        """Remarks still open: read, not yet used by a planned trial and not withdrawn or outweighed."""
        s = self.ses
        if not self._is_read() or s._read_words == s._planned_words:
            return []
        return [item for item in s.parsed["items"] if not item.get("dominated")]

    def _pending(self):
        return self.ses.pending if self.ses._pending_on_base() else None

    def _diagnosis(self, index):
        return next((d for d in self.v3.diag if d["item"] == index), None) if self.ses.parsed["items"] else None

    def open_words(self, on):
        self.edit.setVisible(on)
        self.edit_row.setVisible(not on)
        if on:
            self.words.setPlainText(self.ses._feel.toPlainText())
            self.reach("situation")
            self.words.setFocus()

    def save_words(self):
        words = self.words.toPlainText().strip()[:ses.MAX_SENSATION_CHARS]
        self.cycle.forget_words()
        self.ses._feel.setPlainText(words)
        if words:
            self.ses.interpret()
        self.open_words(False)
        self.sync()

    def withdraw(self, item):
        """Takes one remark out of the description. True when it could; a clause shared by two remarks is edited by hand."""
        words, said = self.ses._feel.toPlainText(), item.get("text") or ""
        shared = sum(other.get("text") == said for other in self.ses.parsed["items"]) > 1
        if not said or shared or words.count(said) != 1:
            self.open_words(True)
            return False
        lines = [re.sub(r"^[\s,.;]+|[\s,;]+$", "", line) for line in words.replace(said, "").split("\n")]
        self.withdrawn.append((self.ses._item_label(item), said))
        self.cycle.forget_words()
        self.ses._feel.setPlainText("\n".join(line for line in lines if line))
        if self.ses._feel.toPlainText():
            self.ses.interpret()
        self.sync()
        return True

    def _withdraw_all(self, items, turn):
        done = [self.withdraw(item) for item in items]
        turn.offer([])
        turn.noted.fill([(None, ui("Retirado. Lo tienes en Descartados por si hay que recuperarlo.") if all(done)
                          else ui("Esa frase dice más de una cosa. Corrígela a mano en «Lo que has contado»."))])

    def bring_back(self, entry):
        self.withdrawn.remove(entry)
        self._note(entry[1])

    def write(self, field, source):
        if field.text() != source.text():
            source.setText(field.text())
            source.editingFinished.emit()
            self.later()

    # -- everything on screen, from what the engineer's panels hold
    def sync(self):
        self.timer.stop()
        s = self.ses
        who = (s._driver.text().strip().casefold(), s._is_demo(), s._digest)
        if who != self.who:                                # another driver, mode or Base: nothing withdrawn carries over
            self.who, self.withdrawn, self.confirm = who, [], None
        self._use_open_recording()
        self._reason()
        self._show_next()
        self._show_question()
        self._show_problems()
        self._show_context()
        self._show_evidence()
        self._show_trial()
        self._show_memory()

    def _use_open_recording(self):
        """The recording open in Telemetry, when it is of the Base's car and circuit and the driver linked no other."""
        s, data = self.ses, self.data
        if not data or not data.path or data.phase not in ("ready", "partial") or s._setup() is None:
            return
        key = (s._digest, data.path)
        if key == self.linked_for:
            return
        found = next((sha for sha, (session, context) in s._contexts.items() if session is not None
                      and context["telemetry"] == "compatible" and Path(session.file_path) == Path(data.path)), None)
        if found is None and s._recording.count() < 2:
            return                                         # the catalogue is still being read
        self.linked_for = key
        index = s._recording.findData(found) if found else -1
        if index > 0 and s._linked is None:
            s._recording.setCurrentIndex(index)
            s._pick_recording()

    def _reason(self):
        """Hypotheses and recommendations of the words as they stand, with the evidence there is now."""
        s, lab = self.ses, self.v3._lab_diag()
        about = (s._digest, s._linked, s._linked in s._measured, s._linked_context()[1]["telemetry"], id(lab) if lab else None)
        stamp = (s._read_words, tuple(reply for _, reply in s._answers), about)
        if stamp == self.stamp or not self._is_read():
            return
        old, self.stamp = self.stamp, stamp
        if old and old[0] == stamp[0] and old[2] != about:
            s._reinterpret_keeping_choices()
        if s.parsed["items"]:
            self.v3.diagnose()

    def _show_next(self):
        rows = engineer_cycle.steps(self.ses.cycle_facts())
        now = next((row for row in rows if row["status"] in ("current", "blocked")), None)
        why = now and now["why"]
        if self.ses._ask and self._live():
            why = "questions_open"
        if why == "no_driver" and not self.ses._read_words:
            why = "no_words"                               # the name only matters once there is something to keep
        if why not in NEXT:
            why = "no_words" if now and now["step"] == "diagnose" else None
        self.step = why
        self.next_text.setText(ui(NEXT[why][0]) if why else ui("Ciclo cerrado. Cuéntame qué queda por mejorar."))
        self.next_button.setVisible(why is not None)
        if why:
            self.next_button.setText(ui(NEXT[why][1]))

    def take_step(self):
        step = self.step
        if step == "no_setup":
            self.bridge.choose_setup()
        elif step == "no_driver":
            self.reach("situation")
            self.driver.setFocus()
        elif step in ("no_words", "questions_open"):
            self.reach("talk")
            self.talk.box.setFocus()
        elif step in ("identity", "no_remark"):
            self.open_words(True)
        else:
            self.reach("trial")

    def _show_question(self):
        s, ask = self.ses, self.ses._ask if self._live() else None
        code = ask["code"] if ask else ""
        choices = PHASES if code.startswith("phase:") or code == "confidence_where" else DOMINATES if code.startswith("contradiction:") else {}
        language = "en" if ui("Ensayo") != "Ensayo" else "es"
        replies = [(words, lambda _=False, words=words: self.say(words)) for words in choices.get(language, ())]
        if ask and len(self._live()) > 1 and ask.get("item") is not None and ask["item"] < len(s.parsed["items"]):
            about = s._item_label(s.parsed["items"][ask["item"]]) + ". "
        else:
            about = ""
        question = s._question_text(code, ask["item"]).replace(" Respóndelo abajo, sin reescribir tu descripción.", "") \
            .replace(" Answer it below, without rewriting your description.", "") if ask else None
        self.talk.question(about + question if ask else None, replies,
                           s.undo_answer if s._answers and self._live() else None)
        self.talk.stop_button.setVisible(not self.cycle._btn_cancel.isHidden())

    # -- problems
    def _problems(self):
        """{group: [(title, note, callback, glyph, chosen)]}"""
        s, live = self.ses, self._live()
        groups = {"Activos": [], "Por comprobar": [], "Resueltos": [], "Descartados": []}
        seen = set()
        for index, item in enumerate(s.parsed["items"] if live else ()):
            if item.get("dominated"):
                groups["Descartados"].append((s._item_label(item), ui("Lo has corregido o no es lo que domina"), None, "swap", False))
                continue
            seen.add((item["symptom"], tuple(item["phases"])))
            relation = s.relations[index] if index < len(s.relations) else None
            note = quiet(read(s._relation_text(relation).removeprefix(" — "))[1]) or ui("Solo lo que notas: sin medida que lo compruebe")
            groups["Activos"].append((s._item_label(item), note, lambda _=False, index=index: self.choose(index), "warn",
                                      index == self.chosen))
        pending = s.pending
        for item in (pending or {}).get("items") or ():
            seen.add((item["symptom"], tuple(item.get("phases") or ())))
            groups["Por comprobar"].append((s._item_label(item), ui("En el ensayo del {date}", date=day(pending["created"])),
                                            lambda _=False: self.reach("trial"), "test", False))
        for record in [r for r in s._past if r.get("result")][:RECORDS]:
            end, date = engineer_cycle.conclude(record), day(record["created"])
            for row, item in zip(end["feel"]["before"], record.get("items") or ()):
                key = (row["symptom"], tuple(row["phases"]))
                if key in seen:
                    continue
                seen.add(key)
                words = item.get("text") or ""
                again = (lambda _=False, words=words: self._note(words)) if words else None
                if row["status"] == "resolved":
                    groups["Resueltos"].append((s._item_label(item), ui("Dijiste que ya no ocurre, ensayo del {date}", date=date),
                                                again, "target", False))
                else:
                    groups["Por comprobar"].append((s._item_label(item), (
                        ui("Seguía tras el ensayo del {date}. Pulsa para retomarlo", date=date) if row["status"] == "persists"
                        else ui("No dijiste cómo quedó, ensayo del {date}. Pulsa para retomarlo", date=date)), again, "history", False))
            if end["outcome"] == "worse":
                groups["Descartados"] += [(s._change_label(change), ui("Empeoró en el ensayo del {date}", date=date), None, "garage", False)
                                          for change in record["changes"]]
        for entry in self.withdrawn:
            groups["Descartados"].append((entry[0], ui("Lo retiraste. Pulsa para recuperarlo"),
                                          lambda _=False, entry=entry: self.bring_back(entry), "swap", False))
        return groups

    def _show_problems(self):
        live = [i for i, item in enumerate(self.ses.parsed["items"]) if item in self._live()]
        if live and self.chosen not in live:
            self.chosen = live[0]
        groups = self._problems()
        clear(self.groups)
        for name, rows in groups.items():
            if not rows:
                continue
            self.groups.addWidget(label(name, "Caption"))
            for title, note, callback, glyph, on in rows:
                row = Problem(title, note, callback or (lambda: None), glyph, on)
                if callback is None:
                    row.setEnabled(False)
                self.groups.addWidget(row)
                if on:
                    line = QHBoxLayout()
                    line.setContentsMargins(40, 0, 0, 4)
                    line.addWidget(action("Ya no ocurre", lambda _=False: self.withdraw(self.ses.parsed["items"][self.chosen])))
                    line.addStretch()
                    self.groups.addLayout(line)
        words = self.ses._feel.toPlainText().strip()
        waiting = bool(words) and not self._is_read()
        if waiting:
            self.groups.addWidget(label("Hay una descripción sin leer", "Small", True))
            self.groups.addWidget(action("Leerla", self.ses.interpret), 0, Qt.AlignLeft)
        elif not any(groups.values()):
            self.groups.addWidget(label("Ninguno todavía. Aparecerán aquí según los cuentes en la conversación.", "Caption", True))
        self.fix_button.setVisible(bool(words))

    def choose(self, index):
        self.chosen = index
        self.sync()
        self.reach("trial")

    # -- context and evidence
    def _show_context(self):
        s, setup = self.ses, self.ses._setup()
        for field, source in ((self.driver, s._driver), (self.conditions, s._conditions), (self.notes, s._notes)):
            if not field.hasFocus() or not field.text():
                field.setText(source.text())
        self.base.setText(setup.name if setup else ui("Elegir reglaje Base"))
        self.base.setToolTip(f"{setup.car}, {setup.track_identity[0] or ''}" if setup else "")
        for mirror in (self.recording, self.objective, self.leg_feel, self.length, *self.legs.values(), *self.outcome):
            mirror.follow()
            mirror.setToolTip(mirror.currentText())
        tried = s.pending and s.pending["id"]
        if tried != self.tried:
            self.tried = tried
            self.judged.clear()
        for field in self.outcome[1:]:
            if field not in self.judged:
                field.setCurrentIndex(-1)
        self.keep_button.setEnabled(len(self.judged) == 2)
        self.recording.setPlaceholderText(ui("Con la Base elegida"))
        notes = [ui("Modo de demostración: nada de esto cuenta como real.")] if s._is_demo() else []
        if setup is None:
            notes.append(ui("Sin Base puedo escucharte y ordenar lo que notas, pero no proponer cambios de reglaje."))
        elif s._linked and self.data and self.data.path and Path(s._linked_context()[0].file_path) == Path(self.data.path):
            notes.append(ui("Uso la grabación que tienes abierta."))
        self.context_note.setText(" ".join(notes))
        self.context_note.setVisible(bool(notes))

    def _stretches(self, limit=3):
        """[(name, start_m, end_m)]: where the linked recording shows what the chosen problem or the driving review say."""
        s, result = self.ses, self.ses._measured_result()
        if not result:
            return []
        out, items = [], self._live()
        relation = s.relations[self.chosen] if items and self.chosen < len(s.relations) else None
        for side in ("seen", "opposite"):
            for corner in (relation or {}).get(side) or ():
                found = next((c for c in result.get("corners") or () if c["id"] == corner), None)
                if found:
                    out.append((ui("Ver {name} en Telemetría", name=corner), found["start_m"], found["end_m"]))
        for item in (result.get("driving_review") or {}).get("items") or ():
            for zone in item.get("zones") or ():
                out.append((ui("Ver la frenada del metro {at}", at=round(zone["start_m"])), max(0, zone["start_m"] - 60),
                            zone["start_m"] + 160))
        return out[:limit]

    def open_stretch(self, start_m, end_m):
        session = self.ses._linked_context()[0]
        self.study({"path": session.file_path, "sha": session.file_sha256}, start_m, end_m)

    def _show_evidence(self):
        s = self.ses
        session, context = s._linked_context()
        if session is None:
            rows = [(None, ui("Sin grabación vinculada: lo que proponga se apoya solo en lo que notas."))]
            if s._setup() is None:
                rows.append((None, ui("Con la Base elegida usaré la grabación abierta si es de su coche y circuito.")))
            elif self.data and self.data.path and s._recording.count() < 2:
                rows.append((None, ui("No hay grabaciones leídas de este coche, así que no puedo usar la que tienes abierta."),
                             (ui("Leer mis grabaciones"), lambda: self.navigate("history"))))
        else:
            rows = sorted(read_all(s._recording_lines()), key=lambda row: ("measured", "calculated", "na", None).index(row[0]))
            if context["telemetry"] == "compatible":
                rows.append((None, ui("Son datos de esa tanda: por sí solos no dicen que el reglaje sea la causa."),
                             *((name, lambda _=False, a=a, b=b: self.open_stretch(a, b)) for name, a, b in
                               (*self._stretches(), (ui("Abrir la grabación"), None, None)))))
        self.evidence.fill(rows)

    # -- the trial
    def _recommendations(self):
        """(row in the engineer's list, recommendation) of the chosen problem."""
        options = self.ses.options
        return [(n, r) for n, r in enumerate(self.v3.recs) if r["option"] < len(options)
                and options[r["option"]]["item"] == self.chosen] if self._live() and options else []

    def _show_trial(self):
        s, v3, live = self.ses, self.v3, self._live()
        pending, other = self._pending(), self.cycle._resume_record
        self.pending_pane.setVisible(bool(pending or other or s.pending))
        self.result_box.setVisible(pending is not None)
        self.resume_button.setVisible(pending is None and other is not None)
        if pending:
            lines = s._plan_text(pending).split("\n")
            changes = [line for line in lines if line.startswith("• ")]
            after = lines[lines.index(changes[-1]) + 1:] if changes else []
            rows = [("hypothesis", quiet(tier) + ". " + what) for tier, _, what in
                    (line[2:].partition(" · ") for line in changes)]
            rows += [("expected", line) for line in after[:-1]] + [(None, line) for line in after[-1:]]
            check = s.cycle_facts()["candidate_check"]
            if check:
                rows.append(("calculated" if check["status"] in ("matches", "differs") else None, candidate_text(check)))
            self.plan.fill([(None, ui("Preparado el {date}: {laps} vueltas por tanda. Aplica tú el cambio en el menú de LMU.",
                                      date=day(pending["created"]), laps=pending["plan"]["laps"]))] + rows)
            legs = self.v3._btn_aba.isEnabled()
            self.evaluate_button.setVisible(legs)
            self.rows_button.setVisible(not legs)
            shown = v3.result or v3._aba.text() in (v3_text("aba_reading"), v3_text("aba_stale"), v3_text("v5.short_reading"))
            self.reading.fill([("calculated", v3._aba.text())] if shown else
                              [] if legs else [(None, ui("Para comparar las tandas hace falta leer antes tu historial. "
                                                         "Puedes guardar tu resultado sin compararlas."))])
        elif other or s.pending:
            record = other or s.pending
            self.plan.fill([(None, ui("Hay un ensayo del {date} sin resultado, con la Base «{setup}» en {track}.", date=day(record["created"]),
                                      setup=record["setup"]["name"], track=record["context"][2] or "—"))])
            self.resume_button.setText(ui("Continuarlo"))
        self.trial_note.setVisible(bool(self.trial_note.text()))
        self._show_hypotheses(live)
        self._show_advice(live, pending)
        last = engineer_cycle.last_closed(s._past)
        self.last_pane.setVisible(last is not None and not live)
        if last:
            self.last.fill(self._conclusion(last))

    def _conclusion(self, record):
        end = engineer_cycle.conclude(record)
        measured = end["basis"] == "measured" and end["outcome"] in ("improved", "worse")
        changes = "; ".join(self.ses._change_label(change) for change in record["changes"])
        rows = [("validated" if measured else "said", f"{day(record['created'])}: {changes}. " + self.ses.conclusion_text(end))]
        figures = (record["result"].get("measured") or {})
        if figures.get("status") == "measured":
            rows += [read(line) for line in self.ses._measured_text(figures).split("\n")]
        else:
            rows.append((None, ui("Sin medida atribuible: es tu valoración, no un resultado validado.")))
        return rows

    def _show_hypotheses(self, live):
        self.hypothesis_pane.setVisible(bool(live) or not self.pending_pane.isVisibleTo(self.trial))
        if not live:
            self.about.hide()
            self.hypotheses.fill([(None, ui("Cuando cuentes qué hace el coche, aquí verás las explicaciones posibles, "
                                            "qué las apoya y cómo distinguirlas."))])
            return
        self.about.setText(self.ses._item_label(self.ses.parsed["items"][self.chosen]))
        self.about.show()
        found, rows = self._diagnosis(self.chosen), []
        if found:
            rows.append(self._category(found))
            for h in found["hypotheses"]:
                rows.append(("hypothesis", ui("{family}. Indicios a favor: {support}; en contra: {against}. Para distinguirla, {test}.",
                                              family=v3_text("hyp." + h["family"]), support=len(h["support"]),
                                              against=len(h["contradiction"]), test=v3_text(h["discriminating_test"]))))
            rows += [read(line) for line in self.v3._physics_lines(found, self.ses.parsed["items"], self.v3._lab_diag() is not None)]
        rows += [(None, self.ses._question_text(ask["code"], ask["item"])) for ask in self.ses.parsed["asks"]
                 if ask["item"] == self.chosen and not ask["code"].startswith(ses.ANSWERABLE)]
        self.hypotheses.fill(rows)

    def _show_advice(self, live, pending):
        recs = self._recommendations()
        self.advice_pane.setVisible(bool(live))
        clear(self.advice)
        picked = self.v3._recs.currentRow()
        if recs and picked not in [n for n, _ in recs]:
            picked = recs[0][0]
            self.v3._recs.setCurrentRow(picked)
        for n, r in recs[:6]:
            blocked = ui("No se puede ensayar ahora") if r["blocked"] else quiet(coach_text(f"ses.tier.{r['tier']}"))
            self.advice.addWidget(Problem(f"{ui(SETTINGS.get(r['param'], r['param']))}: {coach_text('dir.' + r['direction'])}",
                                          f"{blocked}. {r['param']}",
                                          lambda _=False, n=n: self.pick(n), "garage", n == picked))
        found = self._diagnosis(self.chosen) if live else None
        rows = []
        if live and self.ses._setup() is None:
            rows = [(None, ui("Para proponer un ajuste necesito tu reglaje Base."), (ui("Elegir reglaje Base"), self.bridge.choose_setup))]
        elif live and not recs:
            rows = [(None, ui("Responde antes a la pregunta abierta.") if self.ses._ask else coach_text("ses.no_options"))]
        elif recs:
            rows = self._detail_rows(next(r for n, r in recs if n == picked))
            if found and found["category"] == "driving":
                rows.insert(0, ("calculated", ui("Empieza por la conducción: en tus vueltas rápidas ya lo haces de otra forma.")))
        self.detail.fill(rows)
        current = self.v3._rec() if recs else None
        for part in (self.length, self.prepare_button, self.garage_button):
            part.setVisible(bool(recs))
        self.prepare_button.setEnabled(bool(current) and not current["blocked"] and self.ses.pending is None)
        self.prepare_button.setToolTip(ui("Primero cierra el ensayo en marcha") if self.ses.pending else "")

    def _detail_rows(self, r):
        """The engineer's own sentences on one recommendation, each under what it is worth."""
        mapping, limits, effect = r["mapping"], r["limits"], r["effect"]
        rows = [("measured", ui("Ahora está en {value} (posición {raw}).", value=r["annotation"] or "—", raw=r["raw"])),
                ("measured", v3_text(f"range.{limits['status']}", lo=limits["min"], hi=limits["max"], cur=limits["current"])),
                ("hypothesis", coach_text("dir." + r["direction"]) + ". " + (
                    v3_text("rec.target", target=mapping["target_raw"], expected=f" ({mapping['expected']})" if mapping.get("expected") else "")
                    if mapping.get("target_raw") is not None else v3_text("rec.no_target"))),
                ("expected", coach_text(f"ses.code.{r['code']}") + "; " + (v3_text(
                    f"effect.{effect['direction']}", metric=self._metric(effect["metric"])) if effect else v3_text("effect.none"))),
                ("expected", ui("Riesgo: {risk}.", risk=coach_text(f"risk.{r['risk']}"))),
                ("rule", v3_text("hyp.test_one"))]
        if r["previous"]:
            rows.append(("said", ui("Ya probado: {list}.", list=", ".join(
                f"{day(p['date'])} {coach_text('ses.verdict.' + p['verdict'])}" for p in r["previous"][:3]))))
        return rows

    @staticmethod
    def _metric(name):
        from stintoryx.ui.widgets.performance_lab_texts import text as lab_text
        return lab_text(f"metric.{name}")

    def pick(self, row):
        self.v3._recs.setCurrentRow(row)
        self.sync()

    def prepare(self):
        self.v3.prepare()
        if self.v3.to_session():
            self.turn = None
            self.talk.add().answer(ui("Ensayo preparado. Conduce A con la Base, B con el cambio y A2 otra vez con la Base, "
                                      "sin tocar nada más. Después cuéntame cómo ha ido."))
            self.trial_note.setText("")
        else:
            self.trial_note.setText(self.ses._status.text() or self.v3._status.text())
            self.talk.add().answer(self.trial_note.text())
        self.sync()
        self.trial.verticalScrollBar().setValue(0)

    def open_garage(self):
        r = self.v3._rec()
        if r:
            self.bridge.open_evidence({"page": "setup_parameter", "section": r["section"], "param": r["param"], "raw": r["raw"]})

    def evaluate(self):
        self.v3.evaluate()
        self.sync()

    def keep(self):
        self.write(self.notes, self.ses._notes)
        done = self.v3.keep()
        self.trial_note.setText("" if done else self.v3._status.text())
        if done:
            self.turn = None
            turn = self.talk.add()
            turn.answer(ui("Resultado guardado en la memoria de este coche y circuito."))
            last = engineer_cycle.last_closed(self.ses._past)
            turn.noted.fill(self._conclusion(last) if last else [])
        self.sync()

    # -- memory
    def _store(self):
        return getattr(self.cycle.driver, "memory", None)

    def _show_memory(self):
        s = self.ses
        setup = s._setup()
        self.tests.fill([("said" if record.get("result") else None, s._memory_line(record)) for record in s._past[:12]] or
                        [(None, ui("Ninguno todavía.") if setup else ui("Elige la Base para ver los ensayos de ese coche y circuito."))])
        lessons = self.v3.lessons_lines() if setup else []
        self.lessons.fill([("validated" if kind == "measured" else "said", words) for kind, words in lessons] or
                          [(None, ui("Cada ensayo cerrado deja aquí su conclusión."))])
        store, demo = self._store(), s._is_demo()
        items = store.items(demo) if store else []
        thread = store.continuity(demo) if store else None
        key = (tuple((i["id"], i["text"], i.get("value")) for i in items), self.confirm, self.editing, bool(thread),
               store.error if store else None)
        if key == self.memory_key:
            return
        self.memory_key = key
        clear(self.remembered)
        for item in items[:40]:
            self._remembered(item)
        if not items:
            self.remembered.addWidget(label("Nada todavía. Dime «recuerda que…» o escríbelo aquí.", "Caption", True))
        if thread:
            row = QHBoxLayout()
            row.addWidget(label("Conservo el hilo de la última conversación", "Caption", True), 1)
            row.addWidget(action("Olvidarlo", self.forget_thread))
            self.remembered.addLayout(row)
        self.memory_note.setText(ui("No se pudo leer o guardar la memoria. No se ha sobrescrito nada.") if store and store.error else "")
        self.memory_note.setVisible(bool(self.memory_note.text()))

    def _remembered(self, item):
        if item["id"] == self.editing:
            field = QLineEdit(item["text"])
            field.setMaxLength(300)
            field.setAccessibleName(ui("Corregir el recuerdo"))
            field.returnPressed.connect(lambda: self.save_note(item["id"], field.text()))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(action("Guardar", lambda: self.save_note(item["id"], field.text())))
            self.remembered.addLayout(row)
            return
        names = {"driver": "Piloto", "kind": "Tipo de sesión"}
        words = item["text"] if item["kind"] == "note" else f"{ui(names.get(item['key'], item['key']))}: {item['value']}"
        body = label("", "Body", True)
        body.setText(words)
        self.remembered.addWidget(body)
        row = QHBoxLayout()
        if item["kind"] == "note":
            row.addWidget(action("Corregir", lambda: self.edit_note(item["id"])))
        sure = self.confirm == item["id"]
        row.addWidget(action("Olvidar de verdad" if sure else "Olvidar", lambda: self.forget(item["id"])))
        row.addStretch()
        self.remembered.addLayout(row)

    def edit_note(self, key):
        self.editing = key
        self._show_memory()

    def save_note(self, key, words):
        self.editing = None
        if words.strip():
            self._store().update_note(key, words, self.ses._is_demo())
        self._show_memory()

    def forget(self, key):
        """Two clicks: the first asks."""
        if self.confirm == key:
            self._store().remove([key], self.ses._is_demo())
            self.confirm = None
        else:
            self.confirm = key
        self._show_memory()

    def add_note(self):
        if self._store() and self.new_note.text().strip() and self._store().add_note(self.new_note.text(), self.ses._is_demo()):
            self.new_note.clear()
        self._show_memory()

    def forget_thread(self):
        self._store().clear_continuity(self.ses._is_demo())
        self._show_memory()

"""The Engineer's conversation hands what it does not know to the driver's own data, off the GUI thread."""
from __future__ import annotations

import json
import threading

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from stintoryx.engineering import engineer_cycle
from stintoryx.engineering.driver_answers import DriverAnswers, Sources
from stintoryx.ui.widgets.engineer_cycle_panel import EngineerCyclePanel
from stintoryx.ui.widgets.race_engineer import RaceEngineerView
from tests.test_driver_answers import FakeRun, _catalog, spanish  # noqa: F401


@pytest.fixture
def panel(tmp_path):
    QApplication.instance() or QApplication([])
    p = EngineerCyclePanel(engineer_cycle_facts)
    src = Sources(index_path=_catalog(tmp_path), results_dir='R', log_folder=tmp_path, run=FakeRun(),
                  events_path=tmp_path / 'e.json', engineer_log=tmp_path / 'l.json', journal_path=tmp_path / 'j.json',
                  training_path=tmp_path / 't.json', plans_path=tmp_path / 'p.json', profile_path=tmp_path / 'f.json',
                  style_path=tmp_path / 's.json')
    p.driver = DriverAnswers(src, live_blocked=True)
    p.settings_path = tmp_path / 'ai.json'
    yield p
    p._reader.shutdown()
    p.deleteLater()


def engineer_cycle_facts():
    return {'driver': 'Jon', 'demo': False, 'setup': None}


def _answer(p, question):
    p.ask(question)
    for _ in range(500):
        QApplication.processEvents()
        if not p._driver_job:
            break
        QThread.msleep(10)
    return p._answer.text()


def test_unknown_goes_to_the_drivers_data_and_a_number_answers_its_choice(panel):
    opened = []
    panel.link_requested.connect(opened.append)
    assert '**' not in _answer(panel, 'mejor vuelta en Fuji') and panel.driver.context.pending
    said = _answer(panel, '1')
    assert '1:3' in said and 'MEDIDO' in said and panel._said[-1] == ('1', said)
    assert not panel._btn_go.isHidden()
    panel._btn_go.click()
    assert opened and opened[0]['page'] == 'lap'
    assert 'catálogo del Historial' in _answer(panel, '¿de dónde sale?')


def test_what_is_not_the_drivers_data_is_still_clarified_and_known_topics_stay(panel):
    assert 'No sé a qué te refieres' in _answer(panel, 'escribe un poema')
    calls = []
    panel.driver.ask = lambda q: calls.append(q)
    assert panel.ask('qué falta')['intent'] == 'missing' and not calls and not panel._driver_job


def test_the_files_are_read_off_the_gui_thread_and_a_cancel_is_told(panel):
    started, release, seen = threading.Event(), threading.Event(), []

    def slow(_question):
        from stintoryx.core.command_cancellation import checkpoint
        seen.append(threading.current_thread() is threading.main_thread())
        started.set()
        release.wait(5)
        checkpoint()
    panel.driver.ask = slow
    panel.ask('escribe un poema')
    assert started.wait(5) and seen == [False]
    panel._btn_cancel.click()
    release.set()
    assert panel._answer.text() == 'Consulta cancelada.' and not panel._driver_job


def test_the_view_keeps_a_test_journals_data_together(tmp_path):
    QApplication.instance() or QApplication([])
    view = RaceEngineerView(journal_path=tmp_path / 'race_trials.json')
    try:
        src = view._cycle.driver.sources
        assert {p.parent for p in (src.index_path, src.events_path, src.engineer_log_path, src.training_path,
                                   src.plans_path, src.profile_path, src.style_path)} == {tmp_path}
        assert view._cycle.driver.memory.path == tmp_path / 'relmu_memory.json'
        assert json.loads(json.dumps(src.results_dir())) is None
    finally:
        view.shutdown()
        view.deleteLater()

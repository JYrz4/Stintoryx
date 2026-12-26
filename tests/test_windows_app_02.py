"""WINDOWS-APP-02: the setup survey runs in a helper process (same result, thread fallback, killed on close); the
Engineer's shell takes its pages after being attached (one navigation button per page, same order)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from stintoryx.setups import setup_recordings as sr
from tests.test_coach_setup_link import _wait, _world, qapp  # noqa: F401 (fixture)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]


def test_the_helper_process_gives_the_same_survey(tmp_path):
    a, b, recs = _world(tmp_path)
    corrections = {'r5': {'svm_sha': a.digest, 'svm_name': a.name}}
    payload = {'sessions': recs, 'setups': [sr.setup_to_json(x) for x in (a, b)], 'corrections': corrections}
    assert sr.setup_from_json(json.loads(json.dumps(sr.setup_to_json(a)))) == a
    out = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.setups.setup_recordings'], input=json.dumps(payload),
                         capture_output=True, text=True, cwd=ROOT, timeout=60)
    items = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
    assert [i['type'] for i in items] == ['result', 'done']
    assert items[0]['survey'] == json.loads(json.dumps(sr.survey(recs, [a, b], corrections)))
    bad = subprocess.run([sys.executable, '-B', '-m', 'stintoryx.setups.setup_recordings'], input='not json',
                         capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert json.loads(bad.stdout.splitlines()[0]) == {'type': 'error', 'reason': 'read_failed'}


def _box_with_base(tmp_path, qapp):
    from stintoryx.ui.widgets.setup_recordings_panel import SetupRecordingsBox
    a, b, recs = _world(tmp_path)
    box = SetupRecordingsBox()
    box.set_index({'files': {r['file_path']: {'session': r} for r in recs}}, 'stamp', False)
    return box, a, b


def test_the_box_uses_the_helper_and_falls_back_to_a_thread(tmp_path, qapp, monkeypatch):
    box, a, b = _box_with_base(tmp_path, qapp)
    used = []
    real = box._reader.start
    monkeypatch.setattr(box._reader, 'start', lambda payload, item_count=1: used.append(1) or real(payload, item_count))
    box.set_setup(a, [a, b], tmp_path / 'memory.json')
    _wait(qapp, box)
    assert used and {r['sha'] for r in box.rows} >= {'r1', 'r2'}
    helper = {k: v['status'] for k, v in box.surveyed['assoc'].items()}
    # the helper cannot run: the same survey in a thread, nothing lost
    box2, a2, b2 = _box_with_base(tmp_path / 'two', qapp)
    box2._reader.MODULE = 'core.no_such_module_for_this_test'
    box2.set_setup(a2, [a2, b2], tmp_path / 'memory2.json')
    _wait(qapp, box2)
    assert {k: v['status'] for k, v in box2.surveyed['assoc'].items()} == helper
    box.shutdown()
    box2.shutdown()


def test_closing_during_a_survey_ends_its_helper(tmp_path, qapp):
    from PySide6.QtCore import QProcess
    box, a, b = _box_with_base(tmp_path, qapp)
    box.set_setup(a, [a, b], tmp_path / 'memory.json')
    process = box._reader._process
    assert process is not None and box._busy
    box.shutdown()
    assert box._reader._process is None and process.state() == QProcess.NotRunning
    for _ in range(30):                                   # no late answer reaches the closed box
        qapp.processEvents()
        time.sleep(0.01)
    assert box.surveyed is None


def test_the_shell_gets_its_pages_after_being_attached(tmp_path, qapp):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    pages, shell = view._pages, view._shell
    assert shell.parentWidget() is view and pages.count() == 7
    assert [b.text() for b in shell.nav_buttons()] == [pages.tabText(k) for k in range(pages.count())]
    shell.nav_buttons()[3].click()
    assert pages.currentWidget() is view._coach_scroll and shell.nav_buttons()[3].isChecked()
    view._open_engineer_page('setup')
    assert shell.nav_buttons()[pages.currentIndex()].isChecked()
    view.shutdown()

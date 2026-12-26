"""STRATEGY-UX-01: Estrategia › Alternativas con evidencia reads the selected car and circuit on its own (read and show
only: nothing is prepared, frozen or written), clears the previous car at once, reads only the last of a fast switch and
never retries a failed read by itself. SYNTHETIC LMU files (tmp_path)."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from tests.test_perf_strategy_01 import IDENT, _evidence, _hashes, _panel  # noqa: E402

OTHER = ('Ferrari 499P', 'Fuji Speedway')


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(ms=400):
    from PySide6.QtTest import QTest
    QTest.qWait(ms)


def _two(tmp_path):
    """A panel with two identities, IDENT listed first (more results)."""
    panel, rows, files, sent = _panel(tmp_path)
    rows.append({'source': 'lmu', 'session': 'Race', 'car_type': OTHER[0], 'track': OTHER[1], 'path': str(files[0])})
    panel.refresh_identities(select=IDENT)
    return panel, rows, sent


def _select(panel, ident):
    panel._identity.setCurrentIndex(panel._identities.index(ident))


def test_showing_the_page_reads_the_selected_car_without_a_click(tmp_path, qapp):
    from stintoryx.ui.widgets.strategy_v3_texts import text
    panel, rows, sent = _two(tmp_path)
    try:
        panel.show()
        assert sent == []                                          # not before the selection settles
        _wait()
        assert len(sent) == 1 and [r['path'] for r in sent[0]['races']] == [r['path'] for r in rows[:3]]
        assert not panel._busy.isHidden() and panel._status.text() == text('reading', n=3)
        items = panel._on_reply(1, _evidence(sent[0]))
        assert items and panel.items == items and panel.params is not None and panel._busy.isHidden()
        assert panel.prep is None and panel._alts.rowCount() == 0   # nothing is prepared (nor frozen) by itself
        panel.hide()
        panel.show()
        _wait()
        assert len(sent) == 1                                      # already on screen: no second read
    finally:
        panel.close()


def test_selecting_another_car_clears_the_previous_one_at_once_and_reads_it(tmp_path, qapp):
    panel, rows, sent = _two(tmp_path)
    try:
        panel.show()
        _wait()
        panel._on_reply(1, _evidence(sent[0]))
        panel._fields['laps'].setText('40')
        panel._fields['fuel_budget'].setText('100')
        assert panel.prepare() and panel._alts.rowCount() and panel._params.rowCount()
        _select(panel, OTHER)
        assert panel.items == [] and panel.params is None and panel.prep is None     # immediately, before the read
        assert panel._evidence.rowCount() == panel._params.rowCount() == panel._alts.rowCount() == 0
        assert panel._text.text() == '' and not panel._btn_freeze.isEnabled()
        _wait()
        assert len(sent) == 2 and [r['path'] for r in sent[1]['races']] == [rows[3]['path']]
    finally:
        panel.close()


def test_a_fast_switch_reads_only_the_last_car_and_drops_older_replies(tmp_path, qapp):
    panel, rows, sent = _two(tmp_path)
    try:
        panel.show()
        _wait()                                                    # request 1: IDENT, still pending
        for ident in (OTHER, IDENT, OTHER):                        # arrow keys through the list
            _select(panel, ident)
        assert len(sent) == 1
        assert panel._on_reply(1, _evidence(sent[0])) is None and panel.items == [] and not panel._cache
        _wait()
        assert len(sent) == 2 and [r['path'] for r in sent[1]['races']] == [rows[3]['path']]
        assert panel._on_reply(2, _evidence(sent[1])) and panel._identity.currentData() == OTHER
    finally:
        panel.close()


def test_a_failed_read_is_reported_and_never_retried_by_itself(tmp_path, qapp):
    from stintoryx.ui.widgets.strategy_v3_texts import text
    panel, rows, sent = _two(tmp_path)
    try:
        panel.show()
        _wait()
        panel._on_failed(1, 'timeout')
        assert panel._status.text() == text('read_failed', why='timeout') and panel._busy.isHidden()
        assert panel.items == [] and panel.params is None
        _wait()
        assert len(sent) == 1                                      # no loop of automatic retries
        assert panel._btn_read.isEnabled()
        panel._btn_read.click()                                    # the manual re-read stays available
        assert len(sent) == 2 and panel._on_reply(2, _evidence(sent[1]))
    finally:
        panel.close()


def test_returning_to_a_car_reuses_the_verified_cache_with_the_same_result(tmp_path, qapp):
    panel, rows, sent = _two(tmp_path)
    try:
        panel.show()
        _wait()
        first = panel._on_reply(1, _evidence(sent[0]))
        _select(panel, OTHER)
        _wait()
        _select(panel, IDENT)
        _wait()
        assert len(sent) == 3 and sent[2]['mode'] == 'hashes'      # PERF-STRATEGY-01: SHA-256 checked before reuse
        assert panel._on_reply(3, _hashes(sent[2])) == first and panel.metrics['cached'] is True
    finally:
        panel.close()


def test_a_hidden_page_never_reads_and_close_stops_a_pending_auto_read(tmp_path, qapp):
    panel, rows, sent = _two(tmp_path)
    try:
        _select(panel, OTHER)                                      # never shown: nothing is read
        _wait()
        assert sent == []
        panel.show()
        _select(panel, IDENT)
        panel.stop()                                               # shutdown before the selection settles
        _wait()
        assert sent == [] and panel._busy.isHidden()
    finally:
        panel.close()

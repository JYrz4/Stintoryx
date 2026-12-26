"""PERF-STRATEGY-01: the optimisations of Strategy > Alternativas con evidencia give exactly the same results, and the
in-memory cache never serves a changed, added or removed result file. SYNTHETIC LMU files (tmp_path)."""
import math
import os
import random

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions import race_analysis as ra  # noqa: E402
from stintoryx.sessions import race_results as rr  # noqa: E402
from stintoryx.strategy import strategy_v3 as sv  # noqa: E402
from tests.test_race_analysis import race_xml  # noqa: E402


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ------------------------------------------------------------------ the same results, faster
def test_the_listing_parse_gives_the_same_rows_without_the_other_cars_laps(tmp_path):
    path = race_xml(tmp_path / 'r.xml', laps=12, stop_lap=6, extra_session='')
    full, light = rr.parse(path), rr.parse(path, player_laps_only=True)
    assert rr.summary(full) == rr.summary(light)
    for s in light['sessions']:
        for d in s['drivers']:
            assert (d['laps'] != []) == d['player']               # only the player keeps the laps
        other = next(x for x in full['sessions'] if x['tag'] == s['tag'])
        assert [{k: v for k, v in d.items() if k != 'laps'} for d in s['drivers']] == \
            [{k: v for k, v in d.items() if k != 'laps'} for d in other['drivers']]
    assert rr.scan(tmp_path)['rows'] == rr.summary(full)          # the listing uses the light parse
    assert ra.analyze(path, 'Race')['laps']                       # an analysis still reads the whole file


def test_the_class_place_by_bisection_equals_the_full_scan():
    rnd = random.Random(7)

    def naive(drivers, me, at):
        def progress(d):
            done = [l['et'] for l in d['_laps'] if l['et'] is not None and l['et'] <= at + 1e-6]
            return (-len(done), max(done) if done else float('inf'))
        return next(i + 1 for i, d in enumerate(sorted(drivers, key=progress)) if d is me)
    for _ in range(30):
        drivers = []
        for _k in range(rnd.randint(1, 12)):
            et, laps = 72.0, []
            for _n in range(rnd.randint(0, 40)):
                et += rnd.uniform(80, 100)
                laps.append({'et': None if rnd.random() < .05 else round(et, rnd.choice((1, 3)))})
            drivers.append({'_laps': laps})
        me = rnd.choice(drivers)
        cross = ra._crossings(drivers)
        for at in [l['et'] for l in me['_laps'] if l['et'] is not None] + [0.0, 1e9]:
            assert ra._class_place(drivers, me, at, cross) == naive(drivers, me, at) == ra._class_place(drivers, me, at)


@pytest.mark.parametrize('text, value', [('1.5', 1.5), ('-0.0', 0.0), (' 2 ', 2.0), ('nan', None), ('inf', None),
                                         ('-inf', None), ('1e400', None), ('x', None), (None, None), ('', None)])
def test_float_keeps_its_meaning(text, value):
    got = rr._float(text)
    assert got == value and (got is None or math.isfinite(got))


# ------------------------------------------------------------------ the in-memory cache (checked by content)
IDENT = ('Oreca 07', 'Algarve International Circuit')


def _panel(tmp_path, n=3):
    from stintoryx.ui.widgets.strategy_v3_panel import StrategyV3Panel
    files = []
    for k in range(n):
        p = tmp_path / f'r{k}.xml'
        p.write_text(f'result {k}', encoding='utf-8')
        files.append(p)
    rows = [{'source': 'lmu', 'session': 'Race', 'car_type': IDENT[0], 'track': IDENT[1], 'path': str(p)} for p in files]
    panel = StrategyV3Panel()
    panel.races = lambda: rows
    panel.refresh_identities()
    sent = []
    panel._reader.start = lambda req, **kw: sent.append(req) or len(sent)
    panel._reader.cancel = lambda silent=False: None
    return panel, rows, files, sent


def _evidence(req, incomplete=None):
    """What the reader answers to an evidence request: SYNTHETIC evidence, the real SHA-256 of the request's files."""
    from tests.test_strategy_v3 import UTC0, _race
    return [{'type': 'evidence', 'items': sv.evidence_from_results({'a.xml': _race(UTC0)}), 'errors': [],
             'incomplete': incomplete, 'hashes': sv.hashes(req['races'])}]


def _hashes(req):
    return [{'type': 'hashes', 'hashes': sv.hashes(req['races'])}]


def _rewrite_keeping_stats(path, text):
    """Another content of the same size and modification time (what a size + mtime key alone cannot see)."""
    st = path.stat()
    assert len(text.encode()) == st.st_size
    path.write_text(text, encoding='utf-8')
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def test_a_repeated_read_is_served_from_memory_only_after_its_content_is_checked(tmp_path, qapp):
    from stintoryx.ui.widgets.strategy_v3_texts import text
    panel, rows, files, sent = _panel(tmp_path)
    try:
        assert panel.read(IDENT) and 'mode' not in sent[0]
        first = panel._on_reply(1, _evidence(sent[0]))
        assert first and panel.metrics['cached'] is False and len(panel._cache) == 1
        assert panel.read(IDENT) and sent[1]['mode'] == 'hashes'          # the content is checked first (SHA-256)
        assert panel.items == [] and panel._status.text() == text('verifying', n=3)
        assert panel._on_reply(2, _hashes(sent[1])) == first and panel.metrics['cached'] is True
    finally:
        panel.close()


def test_same_size_and_date_but_other_content_is_read_again(tmp_path, qapp):
    """Codex P1-1: a size + mtime_ns key alone would serve the old evidence."""
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        panel._on_reply(1, _evidence(sent[0]))
        _rewrite_keeping_stats(files[1], 'RESULT 1')
        panel.read(IDENT)
        assert sent[1]['mode'] == 'hashes'
        assert panel._on_reply(2, _hashes(sent[1])) is None and panel.metrics.get('cached') is not True
        assert 'mode' not in sent[2] and not panel._cache                 # read whole again, the entry dropped
    finally:
        panel.close()


def test_a_result_that_no_longer_opens_is_never_served_from_memory(tmp_path, qapp):
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        panel._on_reply(1, _evidence(sent[0]))
        panel.read(IDENT)
        unreadable = [{'type': 'hashes', 'hashes': dict(sv.hashes(sent[1]['races']), **{str(files[0]): None})}]
        assert panel._on_reply(2, unreadable) is None and 'mode' not in sent[2]
    finally:
        panel.close()


@pytest.mark.parametrize('change', ['content', 'removed', 'added', 'order'])
def test_a_changed_added_removed_or_reordered_result_is_read_again(tmp_path, qapp, change):
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        panel._on_reply(1, _evidence(sent[0]))
        if change == 'content':
            files[1].write_text('another result, longer', encoding='utf-8')
        elif change == 'removed':
            rows.pop()
        elif change == 'added':
            extra = tmp_path / 'new.xml'
            extra.write_text('new', encoding='utf-8')
            rows.append(dict(rows[0], path=str(extra)))
        else:                                                              # Codex P2-6: the reader keeps request order
            rows.reverse()
        assert panel.read(IDENT) and 'mode' not in sent[1]                 # read whole again, no hash shortcut
    finally:
        panel.close()


def test_a_file_changed_during_the_read_is_read_again_and_never_cached(tmp_path, qapp):
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        files[0].write_text('changed while LMU wrote it', encoding='utf-8')
        assert panel._on_reply(1, _evidence(sent[0])) is None and len(sent) == 2 and not panel._cache
        assert panel._on_reply(2, _evidence(sent[1])) and len(panel._cache) == 1
    finally:
        panel.close()


def test_a_still_unstable_read_after_two_retries_is_never_usable(tmp_path, qapp):
    """Codex P1-2: the third unstable reply was shown and could be prepared and frozen."""
    from stintoryx.ui.widgets.strategy_v3_texts import text
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        for k in range(3):
            files[0].write_text(f'changing again {k} ' * (k + 2), encoding='utf-8')
            assert panel._on_reply(k + 1, _evidence(sent[k])) is None
        assert len(sent) == 3 and panel.items == [] and panel.params is None and panel.prep is None
        assert panel._status.text() == text('changed_during_read') and not panel._cache
        assert panel.read(IDENT) and len(sent) == 4                         # a new read by the driver starts afresh
    finally:
        panel.close()


def test_a_catalogue_reload_during_the_read_discards_the_reply(tmp_path, qapp):
    """Codex P2-4: a later sitting listed during the read: the reply of the older list is not the race's evidence."""
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        later = tmp_path / 'later.xml'
        later.write_text('later sitting', encoding='utf-8')
        rows.append(dict(rows[0], path=str(later)))
        assert panel._on_reply(1, _evidence(sent[0])) is None and not panel._cache
        assert str(later) in [r['path'] for r in sent[1]['races']]          # read again with the new list
    finally:
        panel.close()


def test_a_cache_hit_ends_a_pending_cold_read_and_its_failure(tmp_path, qapp):
    """Codex P2-5: B from memory while A is still being read: A's success or failure never replaces B."""
    panel, rows, files, sent = _panel(tmp_path)
    try:
        other = tmp_path / 'b.xml'
        other.write_text('result b', encoding='utf-8')
        rows.append({'source': 'lmu', 'session': 'Race', 'car_type': 'Ferrari 499P', 'track': 'Fuji Speedway',
                     'path': str(other)})
        panel.refresh_identities(select=IDENT)
        panel.read(('Ferrari 499P', 'Fuji Speedway'))
        panel._on_reply(1, _evidence(sent[0]))                              # B cached
        panel.read(IDENT)                                                   # A: cold, pending (request 2)
        panel.read(('Ferrari 499P', 'Fuji Speedway'))                       # B again: hash check (request 3)
        assert panel._on_reply(2, _evidence(sent[1])) is None               # A's late success: ignored
        status = panel._status.text()
        panel._on_failed(2, 'timeout')                                      # A's late failure: ignored
        assert panel._status.text() == status
        assert panel._on_reply(3, _hashes(sent[2])) and panel.metrics['cached'] is True
    finally:
        panel.close()


def test_an_incomplete_read_is_never_cached(tmp_path, qapp):
    """A result LMU still had open (unreadable now, same stats later) must be read again, never served from memory."""
    panel, rows, files, sent = _panel(tmp_path)
    try:
        panel.read(IDENT)
        assert panel._on_reply(1, _evidence(sent[0], incomplete='unreadable')) is not None
        assert not panel._cache and panel.read(IDENT) and 'mode' not in sent[1]
    finally:
        panel.close()


def test_a_reply_for_the_previous_car_is_never_shown_or_cached(tmp_path, qapp):
    panel, rows, files, sent = _panel(tmp_path)
    try:
        rows.append(dict(rows[0], car_type='Ferrari 499P', track='Fuji Speedway'))
        panel.refresh_identities(select=IDENT)
        panel.read(IDENT)
        panel.read(('Ferrari 499P', 'Fuji Speedway'))                       # fast switch before the reply
        assert panel._on_reply(1, _evidence(sent[0])) is None and panel.items == [] and not panel._cache
    finally:
        panel.close()


def test_a_reload_that_changes_the_identity_on_screen_drops_the_previous_work(tmp_path, qapp):
    """Codex P1-3: the list reloads without A; the selector shows B, so A's evidence and plan go."""
    panel, rows, files, sent = _panel(tmp_path)
    try:
        rows.append({'source': 'lmu', 'session': 'Race', 'car_type': 'Ferrari 499P', 'track': 'Fuji Speedway',
                     'path': str(files[0])})
        panel.refresh_identities(select=IDENT)
        panel.read(IDENT)
        panel._on_reply(1, _evidence(sent[0]))
        panel._fields['laps'].setText('40')
        panel._fields['fuel_budget'].setText('100')
        assert panel.prepare() and panel.items
        del rows[:3]                                                        # A is no longer listed
        panel.races_ready(True)
        assert panel._identity.currentData() == ('Ferrari 499P', 'Fuji Speedway')
        assert panel.items == [] and panel.params is None and panel.prep is None
    finally:
        panel.close()


# ------------------------------------------------------------------ Strategy opened first
def test_strategy_opened_first_asks_for_the_race_list_and_fills_the_selector(tmp_path, qapp):
    from tests.test_competition_center import _view
    from stintoryx.ui.widgets.strategy_v3_texts import text
    view = _view(tmp_path)
    try:
        ap, v3 = view._session_panel.analysis_panel, view._strategy.v3
        asked = []
        ap.load = lambda: asked.append(1)
        ap._loaded_once = False
        view.show()
        view._pages.setCurrentWidget(view._strategy)
        view._strategy._sections.stack.setCurrentIndex(2)                 # Strategy first, Race Analysis never shown
        qapp.processEvents()
        assert asked == [1] and ap._loaded_once and v3._status.text() == text('listing')
        ap.races = [{'source': 'lmu', 'session': 'Race', 'car_type': IDENT[0], 'track': IDENT[1], 'path': 'X:/a.xml'}]
        ap.races_loaded.emit(True)
        assert v3._identity.count() == 1 and v3._status.text() == ''
        view._strategy._sections.stack.setCurrentIndex(0)
        view._strategy._sections.stack.setCurrentIndex(2)
        qapp.processEvents()
        assert asked == [1]                                               # never twice
    finally:
        view.close()


@pytest.mark.parametrize('outcome', ['empty', 'failed'])
def test_an_empty_or_failed_first_list_never_leaves_strategy_listing(tmp_path, qapp, outcome):
    """Codex P2-7: 'Leyendo la lista' stayed forever; a failed first list may be tried again."""
    from tests.test_competition_center import _view
    from stintoryx.ui.widgets.strategy_v3_texts import text
    view = _view(tmp_path)
    try:
        ap, v3 = view._session_panel.analysis_panel, view._strategy.v3
        asked = []
        ap.load = lambda: asked.append(1)
        ap._loaded_once = False
        view.show()
        view._pages.setCurrentWidget(view._strategy)
        view._strategy._sections.stack.setCurrentIndex(2)
        qapp.processEvents()
        assert v3._status.text() == text('listing')
        if outcome == 'empty':
            ap._on_races(1, [{'type': 'races', 'races': {'races': [], 'skipped': {}}}])
            assert v3._status.text() == text('no_races') and ap._loaded_once
        else:
            ap._on_list_failed(1, 'timeout')
            assert v3._status.text() == text('list_failed') and not ap._loaded_once
            assert ap.ensure_races() and asked == [1, 1]                  # tried again, once
    finally:
        view.close()


def test_closing_the_view_ends_a_pending_strategy_read(tmp_path, qapp):
    """Codex P3-8: a late reply after the view closed never starts another read."""
    from tests.test_competition_center import _view
    view = _view(tmp_path)
    v3 = view._strategy.v3
    calls = []
    v3._reader.cancel = lambda silent=False: calls.append('cancel')
    v3._req = {'rid': 4, 'gen': v3._gen, 'mode': 'evidence', 'ident': IDENT, 'pairs': (), 'stats': (), 'retries': 0}
    view.shutdown()
    assert 'cancel' in calls and v3._req is None
    started = []
    v3._reader.start = lambda *a, **k: started.append(a) or 5
    assert v3._on_reply(4, [{'type': 'evidence', 'items': [], 'hashes': {}}]) is None and started == []
    view.close()

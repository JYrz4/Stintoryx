"""SEGMENT-01: verifiable epochs of a recording whose GPS clock goes back (SYNTHETIC recordings).
The original is never written; epochs follow record order; ambiguous events are dropped; corruption is refused;
nothing is stored for a temporary copy."""
import hashlib

import pytest

duckdb = pytest.importorskip('duckdb')
from stintoryx.telemetry import race_segments as seg  # noqa: E402


def _recording(path, epochs, irregular=False, lap_drop=True):
    """epochs: [(t_first, seconds)] at 100 Hz GPS / 10 Hz Lap Dist; a 'Lap' event table every 30 s per epoch."""
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE channelsList(channelName VARCHAR, frequency INTEGER, unit VARCHAR)')
        c.execute("INSERT INTO channelsList VALUES ('GPS Time', 100, 's'), ('Lap Dist', 10, 'm'), ('Odd', 10, 'x')")
        c.execute('CREATE TABLE metadata(key VARCHAR, value VARCHAR)')
        c.execute('CREATE TABLE "GPS Time"(value DOUBLE)')
        c.execute('CREATE TABLE "Lap Dist"(value DOUBLE)')
        c.execute('CREATE TABLE "Odd"(value DOUBLE)')
        c.execute('CREATE TABLE "Lap"(ts DOUBLE, value INTEGER)')
        lap = 0
        for k, (t0, secs) in enumerate(epochs):
            n = int(secs * 100)
            step = '(0.01 + (i % 7 = 0)::INT * 0.03)' if irregular and k == 1 else '0.01'
            c.execute(f'INSERT INTO "GPS Time" SELECT {t0} + sum({step}) OVER (ORDER BY i) - 0.01 FROM range({n}) t(i)')
            c.execute(f'INSERT INTO "Lap Dist" SELECT (i * 3.0) % 1000 FROM range({n // 10}) t(i)')
            events = [(t0 + 30 * j, lap + j) for j in range(int(secs // 30))]
            if not lap_drop and k == 0:
                events = []
            for ts, v in events:
                c.execute('INSERT INTO "Lap" VALUES (?, ?)', [ts, v])
            lap += 100
        c.execute('INSERT INTO "Odd" SELECT range FROM range(5)')       # length unrelated to the clock
    return path


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def _isolated_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(seg, 'segment_dir', lambda: tmp_path / 'segments')


def test_restart_epochs_follow_record_order_and_the_original_is_untouched(tmp_path):
    src = _recording(tmp_path / 'r.duckdb', [(1000.0, 90), (1000.5, 300)])     # same times repeated after a restart
    before = _sha(src)
    segs = seg.list_segments(src)
    assert [s['offered'] for s in segs] == [False, True] and segs[1]['gps_rows'] == [9000, 39000]
    dst, prov = seg.extract(src)
    assert _sha(src) == before and seg.is_segment(dst) and not seg.is_segment(src)
    assert prov['source_sha256'] == before and prov['segment'] == 2 and prov['segment_count'] == 2
    assert prov['dropped'] == ['Odd']                                        # cannot be mapped: NOT AVAILABLE
    with duckdb.connect(str(dst), read_only=True) as c:
        gps = [r[0] for r in c.execute('SELECT value FROM "GPS Time" ORDER BY rowid').fetchall()]
        assert len(gps) == 30000 and gps[0] == pytest.approx(1000.5) and all(b > a for a, b in zip(gps, gps[1:]))
        assert c.execute('SELECT count(*) FROM "Lap Dist"').fetchone()[0] == 3000
        laps = [r[1] for r in c.execute('SELECT * FROM "Lap" ORDER BY rowid').fetchall()]
    assert laps == list(range(100, 110))                                   # only the second epoch's events, by order
    again, _ = seg.extract(src)
    assert again == dst                                                    # an identical extraction is reused


def test_events_without_their_own_restart_drop_the_ambiguous_window(tmp_path):
    src = _recording(tmp_path / 'r.duckdb', [(1000.0, 300), (1000.5, 300)], lap_drop=False)
    # first epoch has no Lap event: a single run fits both epochs -> ambiguous -> repeated window dropped
    dst, _ = seg.extract(src, segment=2)
    with duckdb.connect(str(dst), read_only=True) as c:
        assert c.execute('SELECT count(*) FROM "Lap"').fetchone()[0] == 0


def test_corrupt_clock_and_too_many_rewinds_are_refused(tmp_path):
    src = _recording(tmp_path / 'c.duckdb', [(1000.0, 200), (1000.5, 200)], irregular=True)
    assert [s['offered'] for s in seg.list_segments(src)] == [True, False]  # irregular epoch never offered
    many = _recording(tmp_path / 'm.duckdb', [(1000.0 + i * 0.1, 130) for i in range(seg.MAX_REWINDS + 2)])
    with pytest.raises(ValueError, match='too_many_rewinds'):
        seg.extract(many)
    plain = _recording(tmp_path / 'p.duckdb', [(1000.0, 200)])
    assert seg.list_segments(plain) == []
    with pytest.raises(ValueError, match='no_verifiable_segment'):
        seg.extract(plain)


def test_cleanup_keeps_few_and_clears_on_close(tmp_path):
    folder = seg.segment_dir()
    folder.mkdir(parents=True)
    for i in range(5):
        (folder / f'x{i}.duckdb').write_bytes(b'x')
    seg.cleanup()
    assert len(list(folder.glob('*.duckdb'))) == seg.KEEP_FILES
    seg.cleanup(everything=True)
    assert not list(folder.glob('*.duckdb'))


def test_nothing_is_stored_for_a_segment(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from stintoryx.ui.widgets.race_coach_panel import RaceCoachPanel
    panel = RaceCoachPanel(lambda: (None, None), lambda *a: None, tmp_path / 'journal.json')
    panel._paths = [str(seg.segment_dir() / 'a__tramo2de2.duckdb')]
    panel.result = {'file_sha256': 'f' * 64, 'file': 'a__tramo2de2.duckdb'}
    assert panel._save_feedback([{'x': 1}]) is False                       # never written to the feedback file

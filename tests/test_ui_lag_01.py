"""UI-LAG-01: an orphan DuckDB .wal (a crash) no longer keeps the catalogue watcher polling every 5 s forever, yet such a
file is still never inspected; the opt-in stall probe names the Python code that blocks the Qt thread. SYNTHETIC files."""
import os
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from stintoryx.sessions.race_catalog_index import STALLED_S, CatalogIndex, normalize_folder  # noqa: E402
from tests.test_race_catalog_watcher import FakeReader, make_watcher, recording  # noqa: E402


def _age(path, seconds):
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def test_an_orphan_wal_or_empty_file_is_stalled_not_pending_and_never_inspected(tmp_path):
    folder = tmp_path / 'Telemetry'
    folder.mkdir()
    orphan = recording(folder, 'Fuji_P_crash.duckdb', age_s=6 * 86400)
    (folder / 'Fuji_P_crash.duckdb.wal').write_bytes(b'WAL')
    _age(folder / 'Fuji_P_crash.duckdb.wal', 6 * 86400)
    live = recording(folder, 'Spa_R_live.duckdb', age_s=STALLED_S + 600)        # old file, its .wal still growing
    (folder / 'Spa_R_live.duckdb.wal').write_bytes(b'WAL')
    _age(folder / 'Spa_R_live.duckdb.wal', 5)
    recording(folder, 'Empty.duckdb', data=b'', age_s=STALLED_S + 1)
    recording(folder, 'Starting.duckdb', data=b'', age_s=20)
    plan = CatalogIndex(tmp_path / 'index.json').plan([normalize_folder(folder)])
    names = lambda paths: sorted(os.path.basename(p) for p in paths)          # noqa: E731
    assert names(plan.stalled) == ['Empty.duckdb', 'Fuji_P_crash.duckdb']
    assert names(plan.pending) == ['Spa_R_live.duckdb', 'Starting.duckdb']
    assert plan.inspect == [] and str(orphan.resolve()) not in plan.pending and live.exists()


def test_the_watcher_goes_back_to_idle_polling_with_an_orphan_wal(tmp_path):
    folder = tmp_path / 'Telemetry'
    folder.mkdir()
    recording(folder, 'Fuji_P_crash.duckdb', age_s=6 * 86400)
    (folder / 'Fuji_P_crash.duckdb.wal').write_bytes(b'WAL')
    _age(folder / 'Fuji_P_crash.duckdb.wal', 6 * 86400)
    reader = FakeReader()
    watcher, seen = make_watcher(tmp_path, reader)
    watcher.start()
    watcher.add_folder(folder)
    assert reader.requests == [] and watcher.pending == []
    assert seen['states'][-1] == 'idle' and watcher._poll.interval() == watcher.POLL_IDLE_MS
    watcher.stop()


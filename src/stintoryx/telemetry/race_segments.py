"""SEGMENT-01: the verifiable epochs of an LMU recording whose GPS clock goes back (a session restart).

D1 rejects such a file as a whole (time_nonmonotonic) and its rules stay as they are. This module never changes
D1 nor the original: it copies ONE epoch, read-only, into an isolated temporary DuckDB that D1, Stint and the coach
then read unchanged.

* Epoch limits come from the RECORD ORDER of 'GPS Time' (rowid): each place where the clock goes back starts a new
  epoch. An epoch is offered only if its clock advances at the declared rate (step within 5 % of 1/hz) for at
  least MIN_EPOCH_S; an irregular epoch (corrupt clock) is never offered, and more than MAX_REWINDS rewinds is
  treated as corruption of the whole file (nothing offered).
* A sampled channel is mapped to an epoch by its row index (row = gps_row * hz / gps_hz) only when its length
  matches the GPS duration within one own period; otherwise it is left out of the segment (D1 then reports it
  absent - NOT AVAILABLE, or rejects the segment if it is a core channel).
* Timestamped event tables are split by their own record order (runs between their own rewinds) when exactly one
  in-order mapping of those runs to epochs fits the epochs' time ranges; otherwise only events outside every
  repeated time window are kept (ambiguous ones are dropped).
* The copy carries a 'nexo_segment' table: original path and SHA-256, epoch k of n, record and time limits,
  extraction version and the tables left out. Results of a segment must never be stored as references, feedback
  or measured trials (is_segment): the temporary file is deleted.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

EXTRACTION_VERSION = 2   # 2: events mapped by record order when a single in-order mapping fits
MIN_EPOCH_S = 120.0
MAX_REWINDS = 8          # real Algarve race (13/11): 4 restarts, each back to the same instant (3164.78 s)
STEP_TOLERANCE = 0.05
KEEP_FILES = 3
MAX_AGE_S = 24 * 3600
ONCE = ('channelsList', 'eventsList', 'metadata')
# SECURITY-FIX-01: a shared recording is untrusted. Only tables named like LMU's are copied, within these bounds.
_TABLE_NAME = re.compile(r'[A-Za-z0-9][\w .%()/+-]{0,63}', re.ASCII)
MAX_TABLES = 1024
MAX_ROWS = 400_000       # rows of one event table (a channel is bounded by D1's MAX_SAMPLES)


def segment_dir() -> Path:
    return Path(tempfile.gettempdir()) / 'Stintoryx_segments' / profile_scope()


def profile_scope() -> str:
    """One temporary folder per profile: closing one Stintoryx never deletes another profile's working copies."""
    from stintoryx.core.paths import USER_DIR
    return hashlib.sha256(str(USER_DIR).casefold().encode()).hexdigest()[:16]


def is_segment(path) -> bool:
    try:
        return Path(path).resolve().parent == segment_dir().resolve()
    except (OSError, TypeError, ValueError):
        return False


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _connect(path, source=None, read_only=False):
    """The one way this module opens DuckDB: no extensions, bounded resources, and no file other than `path` and the
    read-only `source` (attached as s). Closed and locked before anything of the recording is read."""
    import duckdb
    conn = duckdb.connect(str(path), read_only=read_only, config={
        'autoload_known_extensions': 'false', 'autoinstall_known_extensions': 'false',
        'threads': '1', 'memory_limit': '512MB', 'max_temp_directory_size': '4GB',
        **({'temp_directory': ''} if read_only else {})})    # a read-only open never spills next to the original
    try:
        conn.execute('SET enable_progress_bar = false')
        if source is not None:
            conn.execute(f"ATTACH '{str(source).replace(chr(39), chr(39) * 2)}' AS s (READ_ONLY)")
        conn.execute('SET enable_external_access = false')
        conn.execute('SET lock_configuration = true')
    except BaseException:
        conn.close()
        raise
    return conn


def find_epochs(conn):
    """[(first gps row, end gps row exclusive, t_first, t_last, regular)] in record order, plus gps hz;
    raises ValueError for files with no usable GPS Time or too many rewinds."""
    from stintoryx.telemetry.race_duckdb import _fetch_values, MAX_SAMPLES
    meta = conn.execute("SELECT frequency, unit FROM channelsList WHERE channelName='GPS Time'").fetchall()
    if len(meta) != 1 or meta[0][1] not in ('s', 'sec') or not isinstance(meta[0][0], int) or meta[0][0] <= 0:
        raise ValueError('time_reference_absent')
    hz = meta[0][0]
    gps, problem = _fetch_values(conn, 'GPS Time', MAX_SAMPLES)
    if problem:
        raise ValueError(f'time_{problem}')
    cuts = [i for i in range(1, len(gps)) if gps[i] < gps[i - 1] - 1e-6]
    if len(cuts) > MAX_REWINDS:
        raise ValueError('too_many_rewinds')
    step, tol = 1.0 / hz, STEP_TOLERANCE / hz
    epochs = []
    for a, b in zip([0] + cuts, cuts + [len(gps)]):
        regular = b - a >= 2 and all(abs((gps[i] - gps[i - 1]) - step) <= tol for i in range(a + 1, b))
        epochs.append((a, b, gps[a], gps[b - 1], regular))
    return epochs, hz


def _event_rows(conn, table, epochs, k):
    """Row numbers (0-based record order) of `table` (a quoted name) that belong to epoch k."""
    ts = [r[0] for r in conn.execute(f'SELECT ts FROM s.main.{table} ORDER BY rowid').fetchall()]
    drops = [i for i in range(1, len(ts)) if ts[i] < ts[i - 1] - 1e-6]
    runs = list(zip([0] + drops, drops + [len(ts)]))
    if ts and None not in ts:
        # Record order: the runs between the table's own rewinds, mapped in order to epochs whose time range holds
        # them. Used only when exactly one such mapping exists (an epoch may have no event of this kind).
        fits = lambda run, e: epochs[e][2] - 1.0 <= min(ts[run[0]:run[1]]) and max(ts[run[0]:run[1]]) <= epochs[e][3] + 1.0
        maps = [m for m in itertools.combinations(range(len(epochs)), len(runs))
                if all(fits(run, e) for run, e in zip(runs, m))]
        if len(maps) == 1:
            return [i for run, e in zip(runs, maps[0]) if e == k for i in range(*run)]
    lo, hi = epochs[k][2], epochs[k][3]
    others = [(e[2], e[3]) for j, e in enumerate(epochs) if j != k]
    keep = []
    for i, t in enumerate(ts):
        if t is None or not lo - 1.0 <= t <= hi + 1.0:
            continue
        if any(o_lo - 1.0 <= t <= o_hi + 1.0 for o_lo, o_hi in others):    # repeated time window: ambiguous
            continue
        keep.append(i)
    return keep


def list_segments(path):
    """Epochs of one recording (read-only); [] when the clock never goes back."""
    from stintoryx.telemetry.race_duckdb import MAX_BYTES
    if Path(path).stat().st_size > MAX_BYTES:
        raise ValueError('invalid_file')
    conn = _connect(path, read_only=True)
    try:
        epochs, hz = find_epochs(conn)
    finally:
        conn.close()
    if len(epochs) < 2:
        return []
    return [{'segment': k + 1, 'of': len(epochs), 'gps_rows': [a, b], 't_first': round(t0, 4), 't_last': round(t1, 4),
             'duration_s': round((b - a - 1) / hz, 2), 'regular': regular,
             'offered': regular and (b - a - 1) / hz >= MIN_EPOCH_S}
            for k, (a, b, t0, t1, regular) in enumerate(epochs)]


def cleanup(keep=(), everything=False):
    """Delete segment copies older than MAX_AGE_S and all but the KEEP_FILES newest (never the ones in `keep`);
    everything=True (Stintoryx closing normally) deletes them all. Runs before each extraction too, so copies left by
    an interrupted session never pile up."""
    folder = segment_dir()
    if not folder.is_dir():
        return
    keep = {Path(p).resolve() for p in keep}
    files = sorted(folder.glob('*.duckdb*'), key=lambda p: p.stat().st_mtime, reverse=True)
    for n, p in enumerate(files):
        if p.resolve() in keep:
            continue
        if everything or n >= KEEP_FILES or time.time() - p.stat().st_mtime > MAX_AGE_S:
            try:
                p.unlink(missing_ok=True)
            except OSError:                       # still open by a reader: the next cleanup removes it
                pass


def extract(path, segment=None):
    """Copy one offered epoch (default: the longest) to segment_dir(); returns (copy path, provenance dict).
    The original is opened read-only and its SHA-256 checked before and after."""
    src = Path(path)
    if src.suffix.lower() != '.duckdb' or not src.is_file() or src.with_name(src.name + '.wal').exists():
        raise ValueError('invalid_file')
    segments = list_segments(src)
    offered = [s for s in segments if s['offered']]
    if not offered:
        raise ValueError('no_verifiable_segment')
    chosen = max(offered, key=lambda s: s['duration_s']) if segment is None else \
        next((s for s in offered if s['segment'] == segment), None)
    if chosen is None:
        raise ValueError('segment_not_offered')
    sha = _sha(src)
    folder = segment_dir()
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / f"{src.stem}__tramo{chosen['segment']}de{chosen['of']}.duckdb"
    if dst.is_file():                                     # reuse an identical extraction of the same original
        try:
            conn = _connect(dst, read_only=True)
            try:
                row = conn.execute('SELECT source_sha256, extraction_version FROM nexo_segment').fetchone()
            finally:
                conn.close()
            if row == (sha, EXTRACTION_VERSION):
                cleanup(keep=[dst])
                return dst, _provenance(dst)
        except Exception:
            pass
        dst.unlink(missing_ok=True)
    cleanup()
    if shutil.disk_usage(folder).free < 2 * src.stat().st_size:
        raise ValueError('not_enough_disk_space')
    tmp = dst.with_name(dst.name + '.partial')             # '*.duckdb*': cleanup() also finds an interrupted one
    tmp.unlink(missing_ok=True)
    try:
        dropped = _copy(src, tmp, chosen, segments)
        conn = _connect(tmp)
        try:
            conn.execute('CREATE TABLE nexo_segment(source_path VARCHAR, source_sha256 VARCHAR, segment INTEGER, '
                         'segment_count INTEGER, gps_first_row BIGINT, gps_end_row BIGINT, t_first DOUBLE, t_last DOUBLE, '
                         'extraction_version INTEGER, dropped VARCHAR)')
            conn.execute('INSERT INTO nexo_segment VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         [str(src), sha, chosen['segment'], chosen['of'], *chosen['gps_rows'], chosen['t_first'],
                          chosen['t_last'], EXTRACTION_VERSION, json.dumps(dropped)])
        finally:
            conn.close()
        if _sha(src) != sha:
            raise ValueError('changed_file')
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)
    return dst, _provenance(dst)


def _copy(src, dst, chosen, segments):
    from stintoryx.telemetry.race_duckdb import MAX_SAMPLES, sql_name
    conn = _connect(dst, source=src)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_catalog='s' AND table_schema='main' "
            f"AND table_type='BASE TABLE' LIMIT {MAX_TABLES + 1}").fetchall()]
        if len(tables) > MAX_TABLES:
            raise ValueError('too_large')
        rates = dict(conn.execute(f'SELECT channelName, frequency FROM s.main.channelsList LIMIT {MAX_ROWS}').fetchall())
        epochs = [(s['gps_rows'][0], s['gps_rows'][1], s['t_first'], s['t_last']) for s in segments]
        k = chosen['segment'] - 1
        gps_hz, (g0, g1) = rates['GPS Time'], chosen['gps_rows']
        gps_n = conn.execute('SELECT count(*) FROM s.main."GPS Time"').fetchone()[0]
        dropped = []
        for t in tables:
            if not _TABLE_NAME.fullmatch(t):               # not an LMU table: never named in a query, only reported
                dropped.append(t)
                continue
            q = sql_name(t)
            cols = [r[0] for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_catalog='s' AND table_schema='main' "
                'AND table_name=? ORDER BY ordinal_position', [t]).fetchall()]
            n = conn.execute(f'SELECT count(*) FROM s.main.{q}').fetchone()[0]
            if t in ONCE:
                if n > MAX_ROWS:
                    raise ValueError('too_large')
                conn.execute(f'CREATE TABLE {q} AS SELECT * FROM s.main.{q} ORDER BY rowid')
            elif 'ts' in cols:
                if n > MAX_ROWS:
                    dropped.append(t)
                    continue
                rows = _event_rows(conn, q, epochs, k)
                ids = ', '.join(map(str, rows)) or '-1'
                conn.execute(f'CREATE TABLE {q} AS SELECT * FROM (SELECT *, row_number() OVER (ORDER BY rowid) - 1 '
                             f'AS _n FROM s.main.{q}) WHERE _n IN ({ids}) ORDER BY _n')
                conn.execute(f'ALTER TABLE {q} DROP COLUMN _n')
            elif t in rates and isinstance(rates[t], int) and rates[t] > 0:
                hz = rates[t]
                # the same duration rule as STINT-01: lengths agree within one own period
                if n > MAX_SAMPLES or abs((n - 1) / hz - (gps_n - 1) / gps_hz) > max(1.0 / hz, 2.0 / gps_hz):
                    dropped.append(t)
                    continue
                a, b = math.ceil(g0 * hz / gps_hz), math.floor((g1 - 1) * hz / gps_hz) + 1
                conn.execute(f'CREATE TABLE {q} AS SELECT * FROM s.main.{q} ORDER BY rowid LIMIT {max(0, b - a)} OFFSET {a}')
            else:
                dropped.append(t)
        conn.execute('DETACH s')
        return dropped
    finally:
        conn.close()


def _provenance(dst):
    conn = _connect(dst, read_only=True)
    try:
        cols = [r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns "
                                           "WHERE table_name='nexo_segment' ORDER BY ordinal_position").fetchall()]
        row = conn.execute('SELECT * FROM nexo_segment').fetchone()
    finally:
        conn.close()
    out = dict(zip(cols, row))
    out['dropped'] = json.loads(out['dropped'])
    return out


def main():
    try:
        payload = json.loads(sys.stdin.readline(16384))
        dst, prov = extract(payload['path'], payload.get('segment'))
        sys.stdout.write(json.dumps({'type': 'result', 'path': str(dst), 'provenance': prov}) + '\n')
        sys.stdout.write(json.dumps({'type': 'done'}) + '\n')
    except ImportError:
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'missing_dependency'}) + '\n')
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').isalnum() else 'read_failed'
        sys.stdout.write(json.dumps({'type': 'error', 'reason': reason}) + '\n')
    except Exception:
        sys.stdout.write(json.dumps({'type': 'error', 'reason': 'read_failed'}) + '\n')
    sys.stdout.flush()


if __name__ == '__main__':
    main()

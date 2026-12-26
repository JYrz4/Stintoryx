"""SECURITY-FIX-01: one regression per confirmed finding of STINTORYX-SECURITY-LAB-01 (SYNTHETIC files only)."""
import codecs
import hashlib
import os
import pyexpat
import re
import subprocess
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip('duckdb')
from stintoryx.core import user_data  # noqa: E402
from stintoryx.sessions import race_results as rr  # noqa: E402
from stintoryx.telemetry import race_duckdb, race_multi, race_segments as seg  # noqa: E402
from tests.test_race_segments import _recording  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture
def segments(tmp_path, monkeypatch):
    monkeypatch.setattr(seg, 'segment_dir', lambda: tmp_path / 'segments')
    return tmp_path


def _hostile(path, marker, column):
    """A restarted recording plus a table whose NAME closes the quotes and asks for a harmless marker file."""
    _recording(path, [(1000.0, 130), (1000.5, 130)])
    name = f"x\"; COPY (SELECT 42) TO '{Path(marker).as_posix()}'; --"
    with duckdb.connect(str(path)) as c:
        c.execute('CREATE TABLE x(ts DOUBLE, value INTEGER)')
        c.execute('CREATE TABLE "' + name.replace('"', '""') + f'"({column})')
        c.execute('INSERT INTO channelsList VALUES (?, 10, ?)', [name, 'x'])
    return path, name


# ------------------------------------------------------------------------------------------- STX-SEC-01 (and 05, 10)
@pytest.mark.parametrize('column', ['ts DOUBLE, value INTEGER', 'value DOUBLE'])
def test_a_table_name_is_never_executed_by_either_recovery(segments, column):
    marker = segments / 'marker.csv'
    src, name = _hostile(segments / 'h.duckdb', marker, column)
    before = _sha(src)
    try:
        dst, prov = seg.extract(src, 1)
    finally:
        assert not marker.exists() and _sha(src) == before
    assert name in prov['dropped']
    with duckdb.connect(str(dst), read_only=True) as c:
        assert name not in {r[0] for r in c.execute('SELECT table_name FROM information_schema.tables').fetchall()}
        assert c.execute('SELECT count(*) FROM "GPS Time"').fetchone()[0] == 13000
    recovered = race_multi.recover(src, segments / 'work', before, detail=False)
    assert len(recovered['segments']) == 2 and not marker.exists() and _sha(src) == before


def test_only_base_tables_of_main_are_copied(segments):
    src = _recording(segments / 'o.duckdb', [(1000.0, 130), (1000.5, 130)])
    with duckdb.connect(str(src)) as c:
        c.execute('CREATE SCHEMA other')
        c.execute('CREATE TABLE other."Elsewhere"(ts DOUBLE, value INTEGER)')
        c.execute('CREATE VIEW "A View" AS SELECT 1.0 AS ts, 2 AS value')
    dst, _ = seg.extract(src, 1)
    with duckdb.connect(str(dst), read_only=True) as c:
        names = {r[0] for r in c.execute('SELECT table_name FROM information_schema.tables').fetchall()}
    assert names == {'channelsList', 'metadata', 'GPS Time', 'Lap Dist', 'Lap', 'nexo_segment'}


def test_every_segment_connection_is_closed_to_the_outside_and_bounded(segments, monkeypatch):
    src = _recording(segments / 'p.duckdb', [(1000.0, 130), (1000.5, 130)])
    seen, real = [], duckdb.connect

    class Watched:
        def __init__(self, conn):
            self.conn, self.sql = conn, []

        def execute(self, sql, *a):
            self.sql.append(sql)
            return self.conn.execute(sql, *a)

        def close(self):
            keys = ('enable_external_access', 'autoload_known_extensions', 'autoinstall_known_extensions',
                    'threads', 'memory_limit', 'max_temp_directory_size', 'lock_configuration')
            seen.append(({k: self.conn.execute('SELECT current_setting(?)', [k]).fetchone()[0] for k in keys},
                         self.sql))
            self.conn.close()

    monkeypatch.setattr(duckdb, 'connect', lambda *a, **k: Watched(real(*a, **k)))
    dst, _ = seg.extract(src, 1)
    assert seg.extract(src, 1)[0] == dst                                  # the cached copy and its provenance too
    assert len(seen) >= 6
    for policy, sql in seen:
        assert policy['enable_external_access'] is False and policy['lock_configuration'] is True
        assert policy['autoload_known_extensions'] is False and policy['autoinstall_known_extensions'] is False
        assert policy['threads'] == 1 and 'MiB' in policy['memory_limit'] and 'GiB' in policy['max_temp_directory_size']
        lock = next(i for i, q in enumerate(sql) if 'lock_configuration' in q)
        assert all(q.startswith(('ATTACH', 'SET ')) for q in sql[:lock])  # locked before any of the file's content


def test_no_read_only_recording_spills_next_to_the_original(tmp_path):
    """SEC-05: DuckDB spills a read-only file's temporaries into <file>.tmp, i.e. into LMU's own folder."""
    calls = [(path, call) for path in (ROOT / 'src').rglob('*.py')
             for call in re.findall(r"duckdb\.connect\(str\(path\), read_only=True, config=\{.*?\}\)",
                                    path.read_text(encoding='utf-8'), re.S)]
    assert len(calls) == 5
    for path, call in calls:
        assert "'temp_directory': ''" in call, path
    src = _recording(tmp_path / 'r.duckdb', [(1000.0, 130), (1000.5, 130)])
    conn = seg._connect(src, read_only=True)
    try:
        assert conn.execute("SELECT current_setting('temp_directory')").fetchone()[0] == ''
    finally:
        conn.close()


def test_identifiers_are_literal():
    assert race_duckdb.sql_name('GPS Time') == '"GPS Time"'
    assert race_duckdb.sql_name('a"b') == '"a""b"'
    with duckdb.connect() as c:
        c.execute('CREATE TABLE t(' + race_duckdb.sql_name('"); DROP') + ' INTEGER)')
        assert c.execute('SELECT column_name FROM information_schema.columns').fetchall() == [('"); DROP',)]


def test_metadata_columns_of_a_recording_are_literal(tmp_path):
    with duckdb.connect(str(tmp_path / 'm.duckdb')) as c:
        c.execute('CREATE TABLE metadata("k"" , (SELECT 1) AS ""z" VARCHAR, value VARCHAR)')
        c.execute("INSERT INTO metadata VALUES ('TrackName', 'Monza')")
        tables = {'metadata'}
        meta = race_duckdb._extract_session_metadata(c, tables, race_duckdb._metadata_columns(c, tables))
    assert meta['circuit_id'] == 'Monza'


def test_a_failed_extraction_leaves_nothing_behind_and_can_be_repeated(segments, monkeypatch):
    src = _recording(segments / 'f.duckdb', [(1000.0, 130), (1000.5, 130)])
    with monkeypatch.context() as m:
        m.setattr(seg, 'MAX_TABLES', 2)
        with pytest.raises(ValueError, match='too_large'):
            seg.extract(src, 1)
    assert not list(seg.segment_dir().glob('*'))
    assert seg.extract(src, 1)[0].is_file()


def test_segments_of_two_profiles_never_share_a_folder(tmp_path):
    out = []
    for home in ('one', 'two'):
        env = {**os.environ, 'STINTORYX_HOME': str(tmp_path / home), 'PYTHONPATH': str(ROOT / 'src')}
        out.append(subprocess.run([sys.executable, '-B', '-c', 'from stintoryx.telemetry import race_segments as s, '
                                   'race_multi as m; print(s.segment_dir()); print(m.recover_root())'],
                                  env=env, capture_output=True, text=True, check=True).stdout.splitlines())
    assert out[0][0] != out[1][0] and out[0][1] != out[1][1]


# ------------------------------------------------------------------------------------------------- STX-SEC-02
def test_the_installer_only_deletes_files_it_shipped():
    iss = (ROOT / 'packaging' / 'stintoryx.iss').read_text(encoding='utf-8')
    deletes = [line for section in ('InstallDelete', 'UninstallDelete')
               for line in iss.partition(f'[{section}]')[2].split('\n[')[0].splitlines() if line.startswith('Type:')]
    assert deletes
    for line in deletes:
        assert line.startswith(('Type: files;', 'Type: dirifempty;')), line
        path = line.split('Name: "')[1].split('"')[0]
        assert path.startswith('{app}\\') and not set('*?') & set(path) and '..' not in path, line
    assert 'function PrepareToInstall' in iss                              # a shared folder is refused, silent or not


# ------------------------------------------------------------------------------------------------- STX-SEC-03 / 04
PROLOG = '<!DOCTYPE rF [\r\n<!ENTITY rFEnt "rFactor Entity">\r\n]>\r\n'
BODY = '<rFactorXML><RaceResults><TrackVenue>Synthetic Autódromo</TrackVenue></RaceResults></rFactorXML>'
DTDS = ('<!DOCTYPE lol [<!ENTITY a "aaaa">]>', '<!DOCTYPE x SYSTEM "file:///c:/x">',
        PROLOG.replace('rFactor Entity', 'another'))
ENCODINGS = [('utf-8', b''), ('utf-8', codecs.BOM_UTF8), ('utf-16-le', codecs.BOM_UTF16_LE),
             ('utf-16-be', codecs.BOM_UTF16_BE), ('utf-16-le', b''), ('utf-16-be', b''), ('iso-8859-1', b'')]


def _xml(path, text, encoding, bom):
    label = 'utf-16' if encoding.startswith('utf-16') else encoding
    path.write_bytes(bom + f'<?xml version="1.0" encoding="{label}"?>\r\n{text}'.encode(encoding))
    return path


@pytest.mark.parametrize('encoding,bom', ENCODINGS)
def test_the_dtd_policy_is_the_same_in_every_encoding(tmp_path, encoding, bom):
    path = tmp_path / 'r.xml'
    assert rr.parse(_xml(path, BODY, encoding, bom))['track'] == 'Synthetic Autódromo'
    assert rr.parse(_xml(path, PROLOG + BODY, encoding, bom))['track'] == 'Synthetic Autódromo'
    for dtd in DTDS:
        with pytest.raises(ValueError, match='^dtd_rejected$'):
            rr.parse(_xml(path, dtd + BODY, encoding, bom))
    with pytest.raises(ValueError, match='^malformed$'):
        rr.parse(_xml(path, PROLOG + BODY[:-20], encoding, bom))


def test_no_other_encoding_reaches_the_parser(tmp_path):
    path = tmp_path / 'r.xml'
    evil = DTDS[0] + BODY
    for raw in (b'<?xml version="1.0" encoding="utf-7"?>' + evil.encode('utf-7'),
                b'<?xml version="1.0" encoding="cp037"?>' + evil.encode('cp037', 'replace'),
                codecs.BOM_UTF32_LE + evil.encode('utf-32-le'),
                codecs.BOM_UTF8 + evil.encode('utf-16-be'),                # a second, undeclared representation
                codecs.BOM_UTF16_LE + ('\x00' + evil).encode('utf-16-le'),
                codecs.BOM_UTF16_LE + BODY[:60].encode('utf-16-le') + b'\x00\xd8',           # isolated surrogate
                b'\xff' + BODY.encode()):
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            rr.parse(path)


def test_the_parser_never_honours_a_declared_encoding():
    """Expat's unknown-encoding handler (CVE-2026-124317) is unreachable: the encoding is forced to UTF-8."""
    import xml.etree.ElementTree as ET
    parser = ET.XMLParser(encoding='utf-8')
    parser.feed('<?xml version="1.0" encoding="x-unknown"?><a>é</a>'.encode('utf-8'))
    assert parser.close().text == 'é'


def test_results_are_bounded_on_the_open_file_and_by_structure(tmp_path, monkeypatch):
    path = _xml(tmp_path / 'r.xml', BODY, 'utf-8', b'')
    with monkeypatch.context() as m:
        m.setattr(rr, 'MAX_BYTES', 32)
        with pytest.raises(ValueError, match='^invalid_file$'):
            rr.parse(path)
    with monkeypatch.context() as m:
        m.setattr(rr, 'MAX_MARKUP', 4)
        with pytest.raises(ValueError, match='^too_complex$'):
            rr.parse(path)
    assert rr.parse(path)['track']                                         # a rejection leaves the reader reusable
    assert rr.scan(tmp_path)['skipped'] == {}


def test_the_runtime_carries_the_audited_fixes():
    """2.8.4 closes the last Expat finding the audit named (CVE-2026-66046 / 76641)."""
    assert tuple(int(n) for n in pyexpat.EXPAT_VERSION.split('_')[1].split('.')) >= (2, 8, 4)
    assert tuple(int(n) for n in duckdb.__version__.split('.')[:3]) >= (2, 0, 1)


# ------------------------------------------------------------------------------------------------- STX-SEC-06 / 07
def test_a_backup_carries_the_track_references_and_restores_them(tmp_path):
    from stintoryx.tracks.race_track_reference_store import ReferenceStore
    home, rel = tmp_path / 'home', 'data/race_track_references.json'
    (home / 'data').mkdir(parents=True)
    ReferenceStore(home / rel).add(
        'Synthetic', identity={'circuit': 'C', 'layout': 'A', 'car': 'X'},
        provenance={'file_name': 's.duckdb', 'file_sha256': 'a' * 64, 'gps_start_s': 0.0, 'gps_end_s': 1.0,
                    'lap_uid': None, 'd1_status': 'plausible', 'recorded_lap_time_s': None},
        hz=1, latitude=[1.0, 1.1], longitude=[2.0, 2.1], times=[0.0, 1.0], lap_dist=[0.0, 1.0])
    copy = user_data.backup('t', dest_root=tmp_path / 'b', source=home)
    assert user_data.verify(copy) == [(rel, 'ok')]
    user_data.restore(copy, target=tmp_path / 'empty')
    assert ReferenceStore(tmp_path / 'empty' / rel).references() == ReferenceStore(home / rel).references()


def test_every_personal_file_the_program_names_is_in_the_backup_list():
    named = set()
    for path in (ROOT / 'src').rglob('*.py'):
        for folder, name in re.findall(r"USER_DIR / '(config|data)' / [\"']([\w.]+\.(?:json|ini))[\"']",
                                       path.read_text(encoding='utf-8')):
            named.add(f'{folder}/{name}')
    assert named and not named - set(user_data.PERSONAL)


@pytest.mark.parametrize('rel', ['../outside.json', 'C:/Windows/win.ini', '/etc/x', 'config/../../outside.json',
                                 'config/unknown.json', 'data/race_logs/../../x.jsonl', 'config/settings.json:ads'])
def test_a_manifest_never_leads_outside_the_personal_files(tmp_path, rel):
    copy = tmp_path / 'b'
    copy.mkdir()
    (tmp_path / 'outside.json').write_text('{}')
    digest = _sha(tmp_path / 'outside.json')
    (copy / user_data.MANIFEST).write_text(f'{digest} *{rel}\n', encoding='utf-8')
    with pytest.raises(ValueError, match='backup_not_verified'):
        user_data.verify(copy)
    with pytest.raises(ValueError, match='backup_not_verified'):
        user_data.restore(copy, target=tmp_path / 'home')
    assert not (tmp_path / 'home').exists()


def test_a_restore_that_fails_halfway_leaves_the_profile_as_it_was(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    (home / 'config').mkdir(parents=True)
    for name in ('settings.json', 'appearance.json'):
        (home / 'config' / name).write_text('old')
    copy = user_data.backup('t', dest_root=tmp_path / 'b', source=home)
    (home / 'config' / 'settings.json').write_text('new')
    (home / 'config' / 'appearance.json').unlink()                          # it did not exist before the restore
    real, calls = Path.replace, []

    def failing(self, target):
        calls.append(target)
        if len(calls) == 2:
            raise OSError('synthetic')
        return real(self, target)
    with monkeypatch.context() as m:
        m.setattr(Path, 'replace', failing)
        with pytest.raises(OSError):
            user_data.restore(copy, target=home)
    assert {p.name: p.read_text() for p in (home / 'config').iterdir()} == {'settings.json': 'new'}


# ------------------------------------------------------------------------------------------------- STX-SEC-08
def test_the_gpu_tool_comes_from_system32_only(tmp_path, monkeypatch):
    from stintoryx.system import gpu_provider
    for name in ('nvidia-smi.exe', 'nvidia-smi.cmd', 'nvidia-smi'):
        (tmp_path / name).write_bytes(b'')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.setenv('SystemRoot', str(tmp_path))
    gpu_provider.reset_cache()
    try:
        found = gpu_provider._find_nvidia_smi()
    finally:
        gpu_provider.reset_cache()
    assert found is None or (Path(found).parent.name.lower() == 'system32' and tmp_path not in Path(found).parents)

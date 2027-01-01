import sys
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

import pytest


release = run_path(str(Path(__file__).resolve().parents[1] / 'packaging' / 'release_layout.py'))


def candidate(root, version):
    stage = root / f'.staging-{version}'
    stage.mkdir()
    names = release['installer_name'](version), release['zip_name'](version)
    (stage / names[0]).write_bytes(b'MZ example')
    (stage / names[1]).write_bytes(version.encode('ascii'))
    release['checksums'](stage, version, names)
    return stage


def test_promote_only_verified_newer_versions(tmp_path):
    older = candidate(tmp_path, '0.1.9')
    latest = release['publish'](older, tmp_path, '0.1.9')
    next_version = candidate(tmp_path, '0.1.10')
    artifact = next_version / 'Stintoryx-0.1.10.zip'
    artifact.write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='checksum'):
        release['publish'](next_version, tmp_path, '0.1.10')
    assert (latest / 'Stintoryx-0.1.9.zip').read_bytes() == b'0.1.9'

    artifact.write_bytes(b'0.1.10')
    assert release['publish'](next_version, tmp_path, '0.1.10') == latest
    assert (latest / artifact.name).read_bytes() == b'0.1.10'
    previous = tmp_path / 'Archive' / '0.1.9'
    assert (previous / 'Stintoryx-0.1.9.zip').read_bytes() == b'0.1.9'
    with pytest.raises(FileExistsError):
        release['publish'](candidate(tmp_path, '0.1.9'), tmp_path, '0.1.9')


def test_latest_with_source_checksums(tmp_path):
    latest = candidate(tmp_path, '0.1.11')
    (latest / 'SHA256SUMS-SOURCES.txt').touch()
    assert release['latest_version'](latest) == '0.1.11'
    (latest / 'SHA256SUMS-0.1.10.txt').touch()
    with pytest.raises(ValueError, match='one version manifest'):
        release['latest_version'](latest)


@pytest.mark.skipif(sys.platform != 'win32', reason='NTFS junction')
def test_retire_archived_junction_before_removing_target(tmp_path):
    import _winapi
    import stat

    target = tmp_path / 'PreparedPublic' / '0.1.11'
    target.parent.mkdir()
    candidate(tmp_path, '0.1.11').rename(target)
    (target / 'SHA256SUMS-SOURCES.txt').touch()
    latest = tmp_path / 'Latest'
    _winapi.CreateJunction(str(target), str(latest))
    stage = candidate(tmp_path, '0.1.12')
    assert release['publish'](stage, tmp_path, '0.1.12') == latest
    archived = tmp_path / 'Archive' / '0.1.11'
    assert archived.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    assert archived.samefile(target) and not latest.samefile(target)
    archived.rmdir()
    assert archived not in archived.parent.iterdir()
    release['verify_release'](target, '0.1.11')
    release['verify_release'](latest, '0.1.12')


def test_source_digest_follows_content_not_checkout(tmp_path):
    for name in ('assets', 'data/tracks/x', 'packaging', 'src/__pycache__'):
        (tmp_path / name).mkdir(parents=True)
    for name in ('LICENSE', 'NOTICE', 'requirements.txt', 'requirements-dev.txt', 'run_stintoryx.py', 'src/a.py'):
        (tmp_path / name).write_bytes(b'one\ntwo\n')
    digest = release['source_digest'](tmp_path)
    (tmp_path / 'src/a.py').write_bytes(b'one\r\ntwo\r\n')
    (tmp_path / 'src/__pycache__/a.pyc').write_bytes(b'cache')
    (tmp_path / 'data/tracks/x/vertices.f32').write_bytes(b'cache')
    assert release['source_digest'](tmp_path) == digest
    (tmp_path / 'src/a.py').write_bytes(b'one\nthree\n')
    assert release['source_digest'](tmp_path) != digest


def test_rename_failure_restores_latest(tmp_path, monkeypatch):
    latest = release['publish'](candidate(tmp_path, '0.1.1'), tmp_path, '0.1.1')
    stage = candidate(tmp_path, '0.1.2')
    rename = Path.rename

    def fail_promotion(path, other):
        if path == stage:
            raise PermissionError('temporary lock')
        return rename(path, other)

    monkeypatch.setattr(Path, 'rename', fail_promotion)
    with pytest.raises(PermissionError, match='temporary lock'):
        release['publish'](stage, tmp_path, '0.1.2')
    assert (latest / 'Stintoryx-0.1.1.zip').read_bytes() == b'0.1.1'
    assert not (tmp_path / '.release.lock').exists()
    assert not (tmp_path / 'Archive' / '0.1.1').exists()


def test_checksums_accept_legacy_zip_first_manifest(tmp_path):
    version = '0.1.1'
    stage = candidate(tmp_path, version)
    manifest = stage / 'SHA256SUMS-0.1.1.txt'
    rows = manifest.read_text(encoding='ascii').splitlines()
    manifest.write_text('\n'.join(reversed(rows)) + '\n', encoding='ascii')

    release['verify_release'](stage, version)


def test_evaluation_is_separate_from_latest(tmp_path):
    latest = release["publish"](candidate(tmp_path, "0.1.3"), tmp_path, "0.1.3")
    manifest = latest / "SHA256SUMS-0.1.3.txt"
    before = manifest.read_bytes()
    previous = release["publish_evaluation"](candidate(tmp_path, "0.1.4"), tmp_path, "0.1.4")
    evaluation = release["publish_evaluation"](candidate(tmp_path, "0.1.5"), tmp_path, "0.1.5")
    assert evaluation == tmp_path / "Evaluation" / "0.1.5"
    assert manifest.read_bytes() == before and previous.is_dir()
    with pytest.raises(FileExistsError):
        release["publish_evaluation"](candidate(tmp_path, "0.1.5"), tmp_path, "0.1.5")


@pytest.mark.parametrize("entry", ["profiles/pilot.json", "tests/fixtures/demo.duckdb",
                                   "PySide6/support/generate_pyi.py", "../escape.dll"])
def test_portable_inventory_rejects_development_and_user_files(tmp_path, entry):
    archive = tmp_path / "Stintoryx-0.1.6.zip"
    with ZipFile(archive, "w") as output:
        output.writestr(f"Stintoryx-0.1.6/{entry}", "")
    with pytest.raises(ValueError, match="Unexpected development or user file"):
        release["verify_zip"](archive, "0.1.6", tmp_path / "Stintoryx.exe")

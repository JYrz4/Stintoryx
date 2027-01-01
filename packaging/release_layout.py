"""Verify and promote a complete Windows release on the same filesystem."""
from contextlib import contextmanager
import hashlib
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile

VERSION_PATTERN = re.compile(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)')


def version_key(version: str) -> tuple[int, ...]:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError(f'Invalid release version: {version}')
    return tuple(map(int, version.split('.')))


def installer_name(version: str) -> str:
    return f'Stintoryx-Setup-{version}.exe'


def zip_name(version: str) -> str:
    return f'Stintoryx-{version}.zip'


def sha256(source: Path) -> str:
    with source.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_digest(root: Path) -> str:
    """One SHA-256 for the source tree a package is built from: sorted `<sha256>  <path>` lines, LF.

    Caches written by Python and by the 3D viewer are not source. Text is hashed with LF line ends, so a Git
    checkout, the exported tree and GitHub's archives of one revision give the same value.
    """
    files = [root / name for name in ('LICENSE', 'NOTICE', 'requirements.txt', 'requirements-dev.txt',
                                      'run_stintoryx.py')]
    for folder in ('assets', 'data/tracks', 'packaging', 'src'):
        files += [path for path in (root / folder).rglob('*') if path.is_file()
                  and '__pycache__' not in path.parts and not path.name.startswith('vertices.')]
    rows = []
    for path in files:
        content = path.read_bytes()
        if b'\0' not in content:
            content = content.replace(b'\r\n', b'\n')
        rows.append(f'{hashlib.sha256(content).hexdigest()}  {path.relative_to(root).as_posix()}\n')
    return hashlib.sha256(''.join(sorted(rows, key=lambda row: row[66:])).encode()).hexdigest()


def checksums(folder: Path, version: str, names: tuple[str, ...]) -> Path:
    manifest = folder / f'SHA256SUMS-{version}.txt'
    rows = [f'{sha256(folder / name)} *{name}' for name in names]
    manifest.write_text('\n'.join(rows) + '\n', encoding='ascii')
    return manifest


def verify_zip(path: Path, version: str, executable: Path) -> None:
    prefix = f'Stintoryx-{version}/'
    required = {'Stintoryx.exe', 'LICENSE.txt', 'THIRD_PARTY_NOTICES.md', 'PRIVACY.md',
                'NOTICE.txt', 'TRADEMARKS.md', 'AI-TRANSPARENCY.md', 'SOURCE.txt',
                'licenses/Qt-LGPL-3.0.txt', 'licenses/Qt-GPL-3.0.txt',
                'licenses/Qt-SOURCE-and-replacement.txt', 'licenses/Qt-third-party-notices.txt',
                'licenses/EncodeSans-OFL-1.1.txt',
                'PySide6/QtWidgets.pyd', 'shiboken6/Shiboken.pyd', 'assets/track-importer.sha256'}
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or any(not name.startswith(prefix) for name in names):
            raise ValueError('Standalone ZIP has an unexpected structure')
        entries = [name.removeprefix(prefix) for name in names]
        blocked = {'tests', 'testdata', 'fixtures', 'scripts', 'packaging', 'profiles',
                   'config', '.git', '.venv', '__pycache__', '.env'}
        for entry in entries:
            parts = PurePosixPath(entry.lower()).parts
            if (not parts or entry.startswith('/') or ':' in entry or chr(92) in entry
                    or '..' in parts or blocked.intersection(parts)
                    or parts[-1].startswith('.env.')
                    or parts[-1] in {'py.typed', 'generate_pyi.py'}
                    or PurePosixPath(entry.lower()).suffix in {'.pyc', '.tmp', '.duckdb', '.log', '.svm'}):
                raise ValueError(f'Unexpected development or user file in ZIP: {entry}')
        if not required <= set(entries):
            raise ValueError('Standalone ZIP is missing files')
        invalid = archive.testzip()
        if invalid is not None:
            raise ValueError(f'Invalid ZIP entry: {invalid}')
        with archive.open(prefix + 'Stintoryx.exe') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha256(executable):
                raise ValueError('Executable in ZIP differs from the compiled program')


def verify_release(folder: Path, version: str) -> None:
    names = (installer_name(version), zip_name(version))
    manifest = folder / f'SHA256SUMS-{version}.txt'
    rows = [f'{sha256(folder / name)} *{name}' for name in names]
    if sorted(manifest.read_text(encoding='ascii').splitlines()) != sorted(rows):
        raise ValueError('Release checksum verification failed')
    with (folder / names[0]).open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise ValueError('Installer is not a Windows executable')


def latest_version(folder: Path) -> str:
    # PreparedPublic also ships an independent checksum list for sources.
    manifests = [p for p in folder.glob('SHA256SUMS-*.txt')
                 if p.name != 'SHA256SUMS-SOURCES.txt']
    if len(manifests) != 1:
        raise ValueError(f'Expected one version manifest in {folder}')
    version = manifests[0].stem.removeprefix('SHA256SUMS-')
    version_key(version)
    return version


@contextmanager
def release_lock(root: Path):
    lock = root / '.release.lock'
    with lock.open('x', encoding='ascii'):
        pass
    try:
        yield
    finally:
        lock.unlink()


def publish_evaluation(stage: Path, releases: Path, version: str) -> Path:
    """Place a verified evaluation beside the stable channel."""
    version_key(version)
    if stage.resolve().parent != releases.resolve() or not stage.name.startswith('.staging-'):
        raise ValueError('Release staging directory must be inside the release root')
    verify_release(stage, version)
    with release_lock(releases):
        evaluation = releases / 'Evaluation'
        evaluation.mkdir(exist_ok=True)
        target = evaluation / version
        if target.exists():
            raise FileExistsError(f'Evaluation already exists: {version}')
        stage.rename(target)
        return target


def publish(stage: Path, releases: Path, version: str) -> Path:
    """Archive Latest and promote the verified candidate, restoring Latest on rename failure."""
    current = version_key(version)
    if stage.resolve().parent != releases.resolve() or not stage.name.startswith('.staging-'):
        raise ValueError('Release staging directory must be inside the release root')
    verify_release(stage, version)
    latest, archive = releases / 'Latest', releases / 'Archive'
    with release_lock(releases):
        archive.mkdir(exist_ok=True)
        existing = [(version_key(path.name), path) for path in archive.iterdir()
                    if path.is_dir() and VERSION_PATTERN.fullmatch(path.name)]
        if existing and current <= max(key for key, _ in existing):
            raise FileExistsError(f'Release must be newer than the archive: {version}')
        previous = None
        if latest.exists():
            old = latest_version(latest)
            if current <= version_key(old):
                raise FileExistsError(f'Release must be newer than Latest: {version}')
            verify_release(latest, old)
            previous = archive / old
            if previous.exists():
                raise FileExistsError(previous)
            latest.rename(previous)
        try:
            stage.rename(latest)
        except OSError:
            if previous is not None and not latest.exists():
                previous.rename(latest)
            raise
    return latest

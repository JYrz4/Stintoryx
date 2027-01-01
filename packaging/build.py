"""Builds Stintoryx for Windows: Nuitka compiles Stintoryx's own Python code to C (none of its .py sources are
shipped), then Inno Setup packs the folder into one installer.

Qt for Python (PySide6/Shiboken6, LGPL-3.0) is NOT compiled: the needed files of the official wheel are copied
unchanged into the program folder (PySide6/, shiboken6/), so a user can replace them with another build of the same
API - the LGPL "replace and relink" right. Stintoryx imports them at run time like any installed package.  Run from the project's own environment:

    .venv\\Scripts\\python.exe packaging\\build.py --public   # the packages offered to the public
    .venv\\Scripts\\python.exe packaging\\build.py            # evaluation package
    .venv\\Scripts\\python.exe packaging\\build.py --no-installer

Output: build/<version>/run_stintoryx.dist and a verified release in Releases/Evaluation unless --stable is passed.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from stintoryx.core.version import VERSION                      # noqa: E402
from stintoryx.cli import WORKER_MODULES                         # noqa: E402
from release_layout import (checksums, installer_name, publish, publish_evaluation, sha256,  # noqa: E402
                            source_digest,
                            verify_zip, version_key, zip_name)

RELEASES = ROOT / 'Releases'
ISCC = Path(os.environ.get('STINTORYX_ISCC') or (Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs' / 'Inno Setup 6' / 'ISCC.exe'))
# Runtime exclusions include test code, the optional AI model and unused heavy modules.
EXCLUDE = ('tests', 'pytest', 'openai', 'zai', 'zai_sdk',
           'mss', 'PIL', 'nexo_offline_engineer', 'tkinter', 'unittest', 'pydoc',
           'PySide6', 'shiboken6')                      # LGPL: shipped as the original files, see copy_qt()
PUBLIC_EXCLUDE = ('stintoryx.engineering._engineer_model_prompts',
                  'stintoryx.ai.config_service', 'stintoryx.ai.providers')
# Where users get the corresponding source (AGPL-3.0 section 6). Change it if you distribute a modified version.
SOURCE_URL = 'https://github.com/JYrz4/Stintoryx'
PUBLIC_TRACK = 'data/tracks/sarthe_v1_1'
PUBLIC_ASSETS = ('assets/ui/check.svg', 'assets/ui/chevron_down.svg', 'assets/ui/stintoryx.ico',
                 'assets/ui/EncodeSans.ttf',
                 'assets/tracks/circuit_de_la_sarthe/corners.json')
# Standard-library modules the uncompiled PySide6/Shiboken6 code imports at run time (compiled code never asks).
QT_RUNTIME_STDLIB = ('inspect', 'typing', 'enum', 'functools', 'collections', 'textwrap',
                     'keyword', 'types', 'warnings', 'ast', 'dis', 'tokenize', 'linecache', 'weakref', 'contextlib',
                     'operator', 'importlib', 'importlib.util', 'importlib.machinery', 'importlib.abc', 'pathlib',
                     'struct', 'copy', 'pprint', 'platform', 'sysconfig', 'json', 'datetime', 'zipfile')
SITE = Path(sys.executable).resolve().parent.parent / 'Lib' / 'site-packages'
# The Qt we use: modules imported by Stintoryx, their DLLs, and the plugins Windows needs (SVG icons, .ico).
QT_FILES = {
    'PySide6': ['__init__.py', '_config.py', '_git_pyside_version.py', 'pyside6.abi3.dll',
                'QtCore.pyd', 'QtGui.pyd', 'QtWidgets.pyd', 'QtOpenGL.pyd', 'QtOpenGLWidgets.pyd',
                'Qt6Core.dll', 'Qt6Gui.dll', 'Qt6Widgets.dll', 'Qt6OpenGL.dll', 'Qt6OpenGLWidgets.dll', 'Qt6Svg.dll',
                'support/__init__.py', 'support/deprecated.py',
                'plugins/platforms/qwindows.dll', 'plugins/platforms/qoffscreen.dll', 'plugins/styles/qmodernwindowsstyle.dll',
                'plugins/imageformats/qsvg.dll', 'plugins/imageformats/qico.dll', 'plugins/iconengines/qsvgicon.dll',
                'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'],
    'shiboken6': ['__init__.py', '_config.py', '_git_shiboken_module_version.py', 'Shiboken.pyd',
                  'shiboken6.abi3.dll', 'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll',
                  'msvcp140_codecvt_ids.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'],
}


def copy_qt(out: Path, public: bool = False) -> None:
    for package, names in QT_FILES.items():
        for name in names:
            if public and name.startswith(('msvcp140', 'vcruntime140')):
                continue
            src, dest = SITE / package / name, out / package / name
            if src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            elif not name.startswith(('msvcp140', 'vcruntime140')):     # runtimes may live in only one package
                raise SystemExit(f'missing Qt file {src}')
    # LGPL self-check: the shipped Qt files are the wheel's own, byte for byte, and the licence material is there.
    import filecmp
    shipped = [p for package in QT_FILES for p in (out / package).rglob('*') if p.is_file()]
    changed = [p for p in shipped if not filecmp.cmp(p, SITE / p.relative_to(out), shallow=False)]
    assert shipped and not changed, f'Qt files differ from the wheel: {changed[:5]}'
    for name in ('Qt-LGPL-3.0.txt', 'Qt-GPL-3.0.txt', 'Qt-third-party-notices.txt', 'Qt-SOURCE-and-replacement.txt'):
        assert (out / 'licenses' / name).is_file(), f'missing licences/{name}'


def nuitka(build: Path, public: bool) -> Path:
    build.mkdir(parents=True)
    importer = ROOT / 'src' / 'stintoryx' / 'tracks' / 'race_track_glb.py'
    digest = build / 'track-importer.sha256'
    digest.write_text(sha256(importer) + '\n', encoding='ascii')
    args = [sys.executable, '-m', 'nuitka', '--standalone', '--assume-yes-for-downloads', '--msvc=latest',
            '--windows-console-mode=disable',
            f'--windows-icon-from-ico={ROOT / "packaging" / "stintoryx.ico"}',
            '--company-name=Stintoryx', '--product-name=Stintoryx', f'--file-version={VERSION}',
            f'--product-version={VERSION}', '--file-description=Stintoryx race engineer',
            '--copyright=(c) 2026 JYrz4 (Stintoryx). AGPL-3.0-only', f'--output-dir={build}', '--output-filename=Stintoryx.exe',
            f'--report={build / "compilation-report.xml"}',
            '--remove-output', '--python-flag=no_docstrings', '--python-flag=-O',
            '--python-flag=dont_write_bytecode',           # nothing is ever written into the program folder
            f'--include-data-files={digest}=assets/track-importer.sha256',
            '--include-package=stintoryx',
            f'--include-data-dir={ROOT / "packaging" / "licenses"}=licenses']
    if public:
        paths = PUBLIC_ASSETS + tuple(f'{PUBLIC_TRACK}/{name}' for name in
                                      ('tileset.json', 'calibration.json', 'centerline.json',
                                       *(f'tile_{n:03}.glb' for n in range(25))))
        args += [f'--include-data-files={ROOT / name}={name}' for name in paths]
    else:
        args += [f'--include-data-dir={ROOT / "data" / "tracks"}=data/tracks',
                 '--noinclude-data-files=data/tracks/*/vertices.f32',
                 '--noinclude-data-files=data/tracks/*/vertices.json',
                 '--noinclude-data-files=data/tracks/*/vertices.*.tmp',
                 f'--include-data-dir={ROOT / "assets"}=assets']
    args += [f'--include-module={m}' for m in sorted(WORKER_MODULES)]
    args += [f'--nofollow-import-to={m}' for m in EXCLUDE + (PUBLIC_EXCLUDE if public else ())]
    args += [f'--include-module={m}' for m in QT_RUNTIME_STDLIB]
    args.append(str(ROOT / 'run_stintoryx.py'))
    env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
    subprocess.run(args, check=True, cwd=ROOT, stdin=subprocess.DEVNULL, env=env)
    out = build / 'run_stintoryx.dist'
    if public:
        from xml.etree import ElementTree
        modules = ElementTree.parse(build / 'compilation-report.xml').getroot().findall('module')
        included = {module.attrib['name'] for module in modules}
        unexpected = sorted(name for name in included if any(
            name == excluded or name.startswith(excluded + '.') for excluded in PUBLIC_EXCLUDE))
        if not included or unexpected:
            raise SystemExit(f'Incorrect public module inventory: {unexpected}')
        for path in out.iterdir():
            if path.name.startswith(('msvcp140', 'vcruntime140')) and path.suffix == '.dll':
                path.unlink()
    assert (out / 'Stintoryx.exe').is_file(), 'Nuitka produced no Stintoryx.exe'
    leaked = [p for p in out.rglob('*.py') if p.relative_to(out).parts[0] not in QT_FILES]
    assert not leaked, f'Python sources in the program folder: {leaked[:5]}'
    copy_notices(out)
    copy_qt(out, public)
    from stintoryx.tracks import race_track_physical as physical
    for card in sorted((out / 'data' / 'tracks').glob(f'*/{physical.CARD}')):
        print(f'Preparing track cache: {card.parent.name}', flush=True)
        model = physical.load_model(physical.read_tileset(card.parent), use_cache=False)
        physical.write_cache(model)
    return out


def copy_notices(out: Path) -> None:
    for source, target in (('LICENSE', 'LICENSE.txt'), ('NOTICE', 'NOTICE.txt'),
                           ('TRADEMARKS.md', 'TRADEMARKS.md'), ('PRIVACY.md', 'PRIVACY.md'),
                           ('THIRD_PARTY_NOTICES.md', 'THIRD_PARTY_NOTICES.md'),
                           ('AI-TRANSPARENCY.md', 'AI-TRANSPARENCY.md'),
                           ('QT-SOURCES.md', 'licenses/Qt-SOURCE-and-replacement.txt')):
        shutil.copyfile(ROOT / source, out / target)
    (out / 'SOURCE.txt').write_text(
        f'Stintoryx {VERSION} - AGPL-3.0-only\n\n'
        f'Codigo fuente correspondiente / Corresponding source:\n'
        f'  {SOURCE_URL}/tree/v{VERSION}\n'
        f'  {SOURCE_URL}/releases/tag/v{VERSION}  (Stintoryx-Source-{VERSION}.zip)\n\n'
        f'SHA-256 del arbol de fuentes / of the source tree (python packaging/build.py --source-digest):\n'
        f'  {source_digest(ROOT)}\n', encoding='ascii', newline='\n')


def installer(dist_dir: Path, destination: Path) -> Path:
    if not ISCC.is_file():
        raise SystemExit(f'Inno Setup not found at {ISCC}')
    subprocess.run([str(ISCC), f'/DAppVersion={VERSION}', f'/DSourceDir={dist_dir}', f'/O{destination}',
                    str(ROOT / 'packaging' / 'stintoryx.iss')], check=True)
    exe = destination / installer_name(VERSION)
    assert exe.is_file()
    return exe


def portable(dist_dir: Path, destination: Path) -> Path:
    archive = destination / zip_name(VERSION)
    temporary = archive.with_suffix('.zip.tmp')
    prefix = f'Stintoryx-{VERSION}'
    with ZipFile(temporary, 'w', compression=ZIP_DEFLATED, compresslevel=6) as zip_file:
        for path in sorted(dist_dir.rglob('*')):
            if path.is_file() and path.suffix != '.pyc':
                zip_file.write(path, f'{prefix}/{path.relative_to(dist_dir).as_posix()}')
        zip_file.writestr(f'{prefix}/LEEME.txt',
                         f'Stintoryx {VERSION}\n\n'
                         'Extrae la carpeta completa y abre Stintoryx.exe.\n'
                         'Tus datos se guardan en %LOCALAPPDATA%\\Stintoryx.\n'
                         'Para abrir la interfaz anterior, ejecuta Stintoryx.exe --classic-ui.\n\n'
                         'Software libre bajo AGPL-3.0-only, sin garantia. Licencia en LICENSE.txt y codigo fuente en SOURCE.txt.\n')
    temporary.replace(archive)
    return archive


def verify_program(folder: Path) -> None:
    reported = folder.parent / 'compiled-version.txt'
    with reported.open('wb') as stdout:
        subprocess.run([str(folder / 'Stintoryx.exe'), '--version'], check=True,
                       cwd=folder, stdout=stdout, stderr=subprocess.PIPE, timeout=20)
    if reported.read_text(encoding='ascii').strip() != VERSION:
        raise SystemExit(f'Incorrect compiled version in {folder}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compile-only', action='store_true', help='Compile and verify without packaging.')
    mode.add_argument('--no-installer', action='store_true', help='Create a ZIP preview under build/.')
    parser.add_argument('--reuse-build', action='store_true', help='Package the existing build of this version.')
    parser.add_argument('--public', action='store_true', help='Build the public packages locally, under build/.')
    parser.add_argument('--source-digest', action='store_true', help='Print the digest recorded in SOURCE.txt.')
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument('--evaluation', action='store_true',
                         help='Stage verified packages under Releases/Evaluation (default).')
    channel.add_argument('--stable', action='store_true',
                         help='Explicitly promote verified packages to Releases/Latest.')
    options = parser.parse_args()
    if options.source_digest:
        print(source_digest(ROOT))
        return
    if (options.stable or options.evaluation) and (options.no_installer or options.compile_only):
        parser.error('--stable and --evaluation require the installer and ZIP packaging step')
    if options.public and (options.stable or options.evaluation):
        parser.error('--public stages locally under build/ and cannot promote a release')
    private = [name for name in PUBLIC_EXCLUDE if any(
        (ROOT / 'src' / (name.replace('.', '/') + suffix)).exists() for suffix in ('', '.py'))]
    if options.public and private:
        raise SystemExit(f'Build public packages from the exported source; private modules here: {private}')
    version_key(VERSION)
    build_name = f'{VERSION}-public' if options.public else VERSION
    build = ROOT / 'build' / build_name
    program = build / 'run_stintoryx.dist'
    if options.reuse_build:
        folder = program
        if not (folder / 'Stintoryx.exe').is_file():
            raise SystemExit(f'No compiled application at {folder}')
    else:
        if build.exists():
            target = build.resolve()
            if target.parent != (ROOT / 'build').resolve() or target.name != build_name:
                raise SystemExit(f'Unexpected build directory: {target}')
            shutil.rmtree(target)
        folder = nuitka(build, options.public)

    verify_program(folder)
    print('program:', folder, flush=True)
    if options.compile_only:
        return
    names = (installer_name(VERSION), zip_name(VERSION))
    if options.no_installer:
        preview = build / 'preview'
        preview.mkdir(exist_ok=True)
        archive = portable(folder, preview)
        verify_zip(archive, VERSION, folder / 'Stintoryx.exe')
        checksums(preview, VERSION, (archive.name,))
        print('preview:', archive, flush=True)
        return

    releases = build / 'candidate' if options.public else RELEASES
    releases.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix=f'.staging-{VERSION}-', dir=releases) as staging:
        stage = Path(staging)
        archive = portable(folder, stage)
        verify_zip(archive, VERSION, folder / 'Stintoryx.exe')
        installer(folder, stage)
        checksums(stage, VERSION, names)
        deliver = publish if options.stable else publish_evaluation
        destination = deliver(stage, releases, VERSION)
    print('release:', destination, flush=True)


if __name__ == '__main__':
    main()

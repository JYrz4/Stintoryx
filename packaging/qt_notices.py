"""Builds packaging/licenses/Qt-third-party-notices.txt from Qt's own attribution data (qt_attribution.json and the
licence files they point to) for the exact Qt version shipped. Qt recommends quoting these statements with the program.

    python packaging/qt_notices.py <dir with qtbase, qtsvg, qtimageformats checked out at the shipped tag>

Over-inclusive on purpose: every component under src/ of those repositories is listed, also ones the Windows build
may not use (an extra notice is harmless; a missing one is not). Build tooling (cmake/), tests and examples are skipped.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'licenses' / 'Qt-third-party-notices.txt'
REPOS = ('qtbase', 'qtsvg', 'qtimageformats')
SKIP = ('cmake', 'tests', 'examples', 'util', 'coin')
SKIP_PARTS = ('testlib',)              # QtTest is not shipped


def entries(src: Path):
    for repo in REPOS:
        for f in sorted((src / repo).rglob('qt_attribution.json')):
            rel = f.relative_to(src / repo).parts
            if rel[0] in SKIP or any(x in rel for x in SKIP_PARTS):
                continue
            data = json.loads(f.read_text(encoding='utf-8'), strict=False)
            for e in data if isinstance(data, list) else [data]:
                files = e.get('LicenseFiles') or ([e['LicenseFile']] if e.get('LicenseFile') else [])
                yield repo, f.parent, e, files


def license_files(src: Path):
    """Paths (relative to each repository) the attribution entries need; used for the sparse checkout."""
    out = set()
    for repo, folder, _e, files in entries(src):
        out |= {(repo, (folder / name).relative_to(src / repo).as_posix()) for name in files}
    return sorted(out)


def build(src: Path) -> str:
    parts = ['Third-party components contained in Qt (Qt Core, Qt GUI, Qt Widgets, Qt OpenGL, Qt SVG, Qt Image Formats)',
             'Generated from Qt\'s qt_attribution.json files for the Qt version shipped with Stintoryx.', '']
    seen = set()
    for repo, folder, e, files in entries(src):
        key = (e.get('Id'), e.get('Version'))
        if key in seen:
            continue
        seen.add(key)
        parts += ['=' * 100, f"{e.get('Name') or e.get('Id')} {e.get('Version', '')}".strip(),
                  f"Qt module: {repo} ({folder.relative_to(src / repo).as_posix()})",
                  f"License: {e.get('License', '')} ({e.get('LicenseId', '')})"]
        copyright = e.get('Copyright')
        if copyright:
            parts.append('Copyright: ' + (' / '.join(copyright) if isinstance(copyright, list) else copyright))
        texts = [folder / name for name in files]
        if not all(p.is_file() for p in texts):
            # a few entries point to files Qt does not ship: use the canonical texts of their SPDX ids instead
            ids = [i.strip('() ') for i in (e.get('LicenseId') or '').replace(' OR ', ' AND ').split(' AND ') if i.strip()]
            texts = [src / repo / 'LICENSES' / f'{i}.txt' for i in ids]
            if not texts or not all(p.is_file() for p in texts):
                raise SystemExit(f"no licence text for {e.get('Id')} in {folder}")
        for path in texts:
            parts += ['', path.read_text(encoding='utf-8', errors='replace').strip()]
        parts.append('')
    return '\n'.join(parts) + '\n'


if __name__ == '__main__':
    src = Path(sys.argv[1])
    if '--list' in sys.argv:
        for repo, rel in license_files(src):
            print(repo, rel)
    else:
        OUT.write_text(build(src), encoding='utf-8')
        print(OUT, OUT.stat().st_size, 'bytes')

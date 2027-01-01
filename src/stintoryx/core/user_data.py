"""ARCH-FIX-03: where the driver's data live, and verifiable backups before any install or update. No Qt.

Three kinds of files, never mixed:
* PERSONAL: the driver's own data (journal, guided sessions, setup memory, profile, feedback, settings,
  appearance, plans, the catalog index, the AI engineer configuration). Not recoverable if lost.
* INSTALLED: resources Stintoryx can reinstall (data/ai_engineer releases and models, data/vehicles). Never in a
  personal backup (hundreds of MB, own manifests).
* LMU ORIGINALS: recordings (.duckdb), results (.xml) and setups (.svm) in LMU's folders. Stintoryx only reads them;
  they are outside this tree and never copied, moved or written here.

user_data_dir() is the one place that resolves the personal location. It stays where the data are today (the
Stintoryx folder: config/ and data/); there is no automatic migration. A future move needs a backup and a decision.
Settings makes and locates backups; nothing in the interface restores one yet (restore() is the tested contract).
"""
from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path

MANIFEST = 'SHA256.txt'
# relative to user_data_dir(); an absent file is simply not backed up (never created)
PERSONAL = ('config/race_trials.json', 'config/race_engineer_sessions.json', 'config/race_setup_memory.json',
            'config/race_driver_profile.json', 'config/race_driver_feedback.json', 'config/settings.json',
            'config/appearance.json', 'config/studio.ini', 'config/ai_providers.json',
            'config/race_ai_engineer.json', 'config/race_reference_laps.json', 'data/strategy_plans.json', 'data/race_catalog_index.json',
            'config/race_events.json',                # COMPETITION-CENTER-01: competition events
            'config/engineer_ai.json',                # ENGINEER-AI-02: the driver's local-model opt-in
            'config/race_training.json',              # PERFORMANCE-COACH-01: training goals and conclusions
            'config/race_driver_style.json',          # ENGINEER-V3: the driver's declared style and its history
            'config/relmu_memory.json',               # what the driver asked the Engineer's conversation to remember
            'config/gaming_profiles.json',            # GAMING-01: the owner's profile per game
            'config/input_overlay.json',              # input overlay preferences (never the LMU authorization)
            'config/games.json',                      # the owner's game library
            'data/race_track_references.json')        # RE-TRACK-REFERENCE-V2.1: manual track references
PERSONAL_FOLDERS = ('data/race_logs',        # RACE-LOG-01: every file inside is personal data
                    'data/gaming')            # GAMING-01: sessions.jsonl (per-game performance summaries)
INSTALLED = ('data/ai_engineer', 'data/vehicles')


def user_data_dir() -> Path:
    """The folder that holds PERSONAL files (Stintoryx: stintoryx.core.paths.USER_DIR, outside the program folder)."""
    from stintoryx.core.paths import USER_DIR
    return USER_DIR


def default_backup_root() -> Path:
    """Next to the Stintoryx folder, never inside it: replacing the Stintoryx folder cannot take the backups with it."""
    return user_data_dir().parent / 'Stintoryx_Backups'


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def backup(reason: str, files=PERSONAL, dest_root=None, source=None) -> Path:
    """Copy the existing `files` (relative paths) to a NEW timestamped folder with SHA256.txt, then verify every
    copy against its source. Raises OSError/ValueError on any problem; never overwrites an older backup."""
    source = Path(source) if source else user_data_dir()
    if files is PERSONAL:
        files = PERSONAL + tuple(p.relative_to(source).as_posix() for folder in PERSONAL_FOLDERS
                                 for p in sorted((source / folder).glob('*.jsonl')))
    tag = ''.join(c if c.isalnum() or c in '-_' else '_' for c in reason)[:40] or 'backup'
    dest = Path(dest_root or default_backup_root()) / f"{datetime.now():%Y%m%d_%H%M%S_%f}_{tag}"
    dest.mkdir(parents=True, exist_ok=False)
    rows = []
    for rel in files:
        rel = Path(rel)
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('invalid_relative_path')
        src = source / rel
        if not src.is_file():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        digest = _sha(src)
        if _sha(target) != digest:
            raise OSError('backup_copy_mismatch')
        rows.append(f'{digest} *{rel.as_posix()}\n')
    (dest / MANIFEST).write_text(''.join(rows), encoding='utf-8')
    return dest


def _inside(root: Path, rel: str) -> Path:
    """root/rel for a file this module backs up, really inside root (links resolved); ValueError otherwise."""
    folder, _, name = rel.rpartition('/')
    known = rel in PERSONAL or (folder in PERSONAL_FOLDERS and name.endswith('.jsonl') and not set('\\:') & set(name))
    path = root / rel
    if not known or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('backup_not_verified')
    return path


def verify(backup_dir) -> list:
    """[(relative path, 'ok' | 'changed' | 'missing')] for every file of a backup's manifest; ValueError when the
    manifest names anything but personal files of this backup."""
    backup_dir = Path(backup_dir)
    out = []
    for line in (backup_dir / MANIFEST).read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        digest, rel = line.split(' *', 1)
        path = _inside(backup_dir, rel)
        out.append((rel, 'missing' if not path.is_file() else 'ok' if _sha(path) == digest else 'changed'))
    return out


def restore(backup_dir, target=None) -> Path:
    """Put a verified backup back. The files it would replace are backed up first ('pre_restore'), so a restore
    can itself be undone. Refuses a backup whose manifest does not verify. Everything is copied and checked first;
    a failure while replacing puts the previous files back."""
    backup_dir = Path(backup_dir)
    rows = verify(backup_dir)
    if not rows or any(state != 'ok' for _rel, state in rows):
        raise ValueError('backup_not_verified')
    target = Path(target) if target else user_data_dir()
    pairs = [(_inside(backup_dir, rel), _inside(target, rel)) for rel in dict(rows)]
    safety = backup('pre_restore', [rel for rel, _ in rows], dest_root=backup_dir.parent, source=target)
    ready, done = [], []
    try:
        for src, dst in pairs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + '.restore_tmp')
            ready.append((tmp, dst))
            shutil.copy2(src, tmp)
            if _sha(tmp) != _sha(src):
                raise OSError('backup_copy_mismatch')
        for tmp, dst in ready:
            tmp.replace(dst)
            done.append(dst)
    except BaseException:
        for dst in done:
            previous = safety / dst.relative_to(target)
            if previous.is_file():
                shutil.copy2(previous, dst)
            else:
                dst.unlink()
        raise
    finally:
        for tmp, _dst in ready:
            tmp.unlink(missing_ok=True)
    return safety

"""Stintoryx entry points for the application and its isolated workers."""
from __future__ import annotations

import importlib
import sys

# Former public --worker spellings remain accepted. New processes use the qualified modules.
LEGACY_WORKERS = {
    'core.isolated_read_worker': 'stintoryx.core.isolated_read_worker',
    'core.race_duckdb': 'stintoryx.telemetry.race_duckdb',
    'core.race_catalog_async': 'stintoryx.sessions.race_catalog_async',
    'core.race_analysis': 'stintoryx.sessions.race_analysis',
    'core.race_engineer_coach': 'stintoryx.engineering.race_engineer_coach',
    'core.race_segments': 'stintoryx.telemetry.race_segments',
    'core.race_results': 'stintoryx.sessions.race_results',
    'core.race_stint': 'stintoryx.telemetry.race_stint',
    'core.live.race_log': 'stintoryx.live.race_log',
    'core.race_multi': 'stintoryx.telemetry.race_multi',
    'core.race_track_reference_reader': 'stintoryx.tracks.race_track_reference_reader',
    'core.setup_recordings': 'stintoryx.setups.setup_recordings',
    'core.strategy_v3': 'stintoryx.strategy.strategy_v3',
}
DEMO_WORKERS = frozenset({'stintoryx.live.__main__', 'stintoryx.live.synthetic'})
OVERLAY_WORKER = 'stintoryx.ui.overlay.worker'
WORKER_MODULES = frozenset(LEGACY_WORKERS.values()) | DEMO_WORKERS | {OVERLAY_WORKER}


def _run_worker(module: str) -> int:
    target = LEGACY_WORKERS.get(module, module)
    if target not in WORKER_MODULES:
        print(f'unknown worker: {module}', file=sys.stderr)
        return 2
    if target in DEMO_WORKERS:
        from stintoryx import live
        if not live.LIVE_BLOCKED or live.APP_SESSION_GRANTS:
            return 2
    sys.argv = [target]
    try:
        # Calling main() works for compiled modules as well as Python modules.
        importlib.import_module(target).main()
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ['--version']:
        from stintoryx.core.version import VERSION
        print(VERSION)
        return 0
    if argv[:1] == ['--worker']:
        return _run_worker(argv[1]) if len(argv) >= 2 else 2
    from stintoryx.ui.stintoryx_app import run
    return run(argv)

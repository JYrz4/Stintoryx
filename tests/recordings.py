"""Optional local fixtures. All recording consumers must open these read-only."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = Path(os.environ.get('STINTORYX_TEST_RECORDINGS', ROOT / '_real_samples'))
SARTHE = SAMPLES / 'Circuit de la Sarthe_P_2026-11-08T20_15_27Z.duckdb'
E2_PACKAGE = Path(os.environ.get('STINTORYX_TEST_E2_ROOT', ROOT / 'build' / 'optional-e2'))

"""Run Stintoryx from a checkout or as a Windows standalone executable."""
import sys
from pathlib import Path

if "__compiled__" not in globals():
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from stintoryx.cli import main


if __name__ == "__main__":
    sys.exit(main())

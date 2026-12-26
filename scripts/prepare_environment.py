"""Prepare Stintoryx in the repository's local virtual environment."""
import argparse
from pathlib import Path
import subprocess
import sys
import sysconfig
import venv

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENT = ROOT / ".venv"


def validate_python() -> None:
    if sys.version_info[:2] != (3, 13) or sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Se requiere Python 3.13 para Windows x64: https://www.python.org/downloads/release/python-31317/")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", action="store_true", help="Instala también herramientas de desarrollo y compilación.")
    options = parser.parse_args()
    validate_python()
    if ENVIRONMENT.resolve() != ENVIRONMENT:
        raise SystemExit("La carpeta .venv enlaza fuera de su ubicación local. Usa una carpeta .venv propia.")
    python = ENVIRONMENT / "Scripts" / "python.exe"
    try:
        if not python.is_file():
            if ENVIRONMENT.exists() and not (ENVIRONMENT / "pyvenv.cfg").is_file() and any(ENVIRONMENT.iterdir()):
                raise SystemExit("La carpeta .venv ya contiene otros archivos. Conserva esos archivos fuera de .venv y vuelve a ejecutar.")
            venv.EnvBuilder(with_pip=True).create(ENVIRONMENT)
        subprocess.run(
            [str(python), "-c", "import sys, sysconfig; "
             "sys.exit(sys.prefix == sys.base_prefix or sys.version_info[:2] != (3, 13) "
             "or sysconfig.get_platform() != 'win-amd64')"],
            check=True,
        )
        requirements = "requirements-dev.txt" if options.dev else "requirements.txt"
        subprocess.run(
            [str(python), "-m", "pip", "--disable-pip-version-check", "install", "-r", str(ROOT / requirements)],
            check=True,
        )
        subprocess.run([str(python), "-m", "pip", "check"], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"No se pudo preparar .venv ({error}). Consulta docs/DESARROLLO.md.") from error
    print("Entorno local preparado. Ejecuta Abrir-Stintoryx.cmd.")


if __name__ == "__main__":
    main()

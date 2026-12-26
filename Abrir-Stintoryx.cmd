@echo off
setlocal
set "STINTORYX_VENV=%~dp0.venv\Scripts"
if not exist "%STINTORYX_VENV%\pythonw.exe" goto preparar
"%STINTORYX_VENV%\python.exe" -c "import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(p) for p in ('PySide6','psutil','duckdb')))" >nul 2>&1
if errorlevel 1 goto preparar
start "" "%STINTORYX_VENV%\pythonw.exe" "%~dp0run_stintoryx.py" %*
exit /b %errorlevel%

:preparar
echo Ejecuta Preparar-Entorno.cmd para instalar las dependencias en .venv.
echo Consulta docs\DESARROLLO.md si el problema persiste.
pause
exit /b 1

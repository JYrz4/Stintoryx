@echo off
setlocal
if defined STINTORYX_PYTHON goto explicit
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0scripts\prepare_environment.py" %*
    goto resultado
)
py -3.13 -c "import sysconfig,sys; sys.exit(sysconfig.get_platform() != 'win-amd64')" >nul 2>&1
if not errorlevel 1 (
    py -3.13 "%~dp0scripts\prepare_environment.py" %*
    goto resultado
)
for /f "delims=" %%P in ('where python.exe 2^>nul ^| findstr /i /v /l "Microsoft\WindowsApps"') do (
    "%%P" -c "import sysconfig,sys; sys.exit(sys.version_info[:2] != (3,13) or sysconfig.get_platform() != 'win-amd64')" >nul 2>&1
    if not errorlevel 1 (
        "%%P" "%~dp0scripts\prepare_environment.py" %*
        goto resultado
    )
)
echo Se requiere Python 3.13 para Windows x64.
echo Descarga Windows installer ^(64-bit^) desde https://www.python.org/downloads/release/python-31317/
echo Si ya lo tienes, indica su python.exe con la variable STINTORYX_PYTHON.
goto fallo

:explicit
"%STINTORYX_PYTHON%" "%~dp0scripts\prepare_environment.py" %*

:resultado
if not errorlevel 1 exit /b 0

:fallo
echo Consulta docs\DESARROLLO.md.
pause
exit /b 1

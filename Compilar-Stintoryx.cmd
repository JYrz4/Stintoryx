@echo off
setlocal
set "STINTORYX_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%STINTORYX_PY%" goto preparar
"%STINTORYX_PY%" -c "import nuitka" >nul 2>&1
if errorlevel 1 goto preparar
if "%~1"=="" (
    "%STINTORYX_PY%" "%~dp0packaging\build.py" --compile-only
) else (
    "%STINTORYX_PY%" "%~dp0packaging\build.py" %*
)
if not errorlevel 1 exit /b 0
echo Consulta docs\DESARROLLO.md para comprobar los requisitos de compilacion.
pause
exit /b 1

:preparar
echo Ejecuta Preparar-Desarrollo.cmd y comprueba los requisitos en docs\DESARROLLO.md.
pause
exit /b 1

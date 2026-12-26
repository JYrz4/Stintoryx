@echo off
setlocal
if exist "%~dp0Releases\Latest\" (
    start "" "%~dp0Releases\Latest"
) else if exist "%~dp0Releases\" (
    start "" "%~dp0Releases"
) else (
    echo No hay distribuciones locales. Consulta docs\DESARROLLO.md.
    exit /b 1
)

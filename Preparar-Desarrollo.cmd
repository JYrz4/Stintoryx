@echo off
call "%~dp0Preparar-Entorno.cmd" --dev
exit /b %errorlevel%

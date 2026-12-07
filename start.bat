@echo off
setlocal
cd /d "%~dp0"
title ESP32 Studio
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\setup.ps1"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" "%~dp0server\app.py"
echo.
echo ESP32 Studio has stopped.
pause
exit /b 0
:failed
pause
exit /b 1

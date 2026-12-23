@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0Tide.exe" (
  start "" "%~dp0Tide.exe"
) else (
  python desktop.py
)
if errorlevel 1 pause

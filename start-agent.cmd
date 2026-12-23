@echo off
cd /d "%~dp0"
if exist "%~dp0Tide.exe" (
    "%~dp0Tide.exe" --agent
) else (
    python bridge.py
)
if errorlevel 1 pause

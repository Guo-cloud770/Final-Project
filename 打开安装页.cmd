@echo off
cd /d "%~dp0"
if exist "%~dp0安装中心.html" (
  start "" "%~dp0安装中心.html"
) else (
  python app.py --install-page
)

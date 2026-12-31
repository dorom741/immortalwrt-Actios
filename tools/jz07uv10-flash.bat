@echo off
setlocal
cd /d "%~dp0" || exit /b 1
powershell.exe -NoProfile -File "%~dp0jz07uv10-flash.ps1"
exit /b %errorlevel%

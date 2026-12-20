@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_staging_desktop.ps1" %*
exit /b %ERRORLEVEL%

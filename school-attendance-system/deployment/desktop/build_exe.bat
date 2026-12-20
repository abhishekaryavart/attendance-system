@echo off
echo Building IndicPro AttendanceSystem Production Desktop Executable (HTTPS: https://erp.indicpro.com)...
cd /d "%~dp0..\.."
python -m PyInstaller --noconfirm --clean AttendanceSystem.spec
echo Build complete. Executable generated at dist\AttendanceSystem.exe
pause

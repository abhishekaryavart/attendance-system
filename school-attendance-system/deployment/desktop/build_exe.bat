@echo off
echo Building IndicPro AttendanceSystem Desktop Executable...
cd /d "%~dp0..\.."
python -m PyInstaller --noconfirm --clean desktop_app/build/AttendanceSystem.spec
echo Build complete. Executable generated at dist\AttendanceSystem.exe
pause

@echo off
rem Builds GapFinder.exe next to this file (needs Python 3.11+ on Windows).
cd /d "%~dp0"
python -m pip install -r requirements.txt -r requirements-app.txt pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name GapFinder --add-data "config.toml;." --exclude-module tkinter gap_finder_gui.py
if errorlevel 1 goto :fail
copy /Y dist\GapFinder.exe GapFinder.exe >nul
echo.
echo Done: GapFinder.exe is ready in this folder.
pause
exit /b 0
:fail
echo Build failed.
pause

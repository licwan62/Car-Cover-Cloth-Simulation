@echo off
cd /d "%~dp0"
python scripts\tools\build_blender_addon.py
if errorlevel 1 (
    pause
    exit /b 1
)
start "" explorer.exe "%CD%\output\blender-addon"

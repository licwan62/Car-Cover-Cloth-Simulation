@echo off
cd /d "%~dp0"
python -X utf8 scripts\automation\server.py
if errorlevel 1 pause

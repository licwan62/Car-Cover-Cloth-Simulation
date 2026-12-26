@echo off
call "%~dp0scripts\tools\handoff.cmd" finish "%~1"
exit /b %ERRORLEVEL%

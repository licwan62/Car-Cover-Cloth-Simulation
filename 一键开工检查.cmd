@echo off
call "%~dp0scripts\tools\handoff.cmd" start "%~1"
exit /b %ERRORLEVEL%

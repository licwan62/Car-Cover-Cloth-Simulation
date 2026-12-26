@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0..\.." || exit /b 2
set "RUNTIME="
where uv.exe >nul 2>&1 && for /f "delims=" %%P in ('uv python find ">=3.11" 2^>nul') do set "RUNTIME=%%P"
if defined RUNTIME goto run
where py.exe >nul 2>&1 && for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "RUNTIME=%%P"
if not defined RUNTIME set "RUNTIME=python"
:run
"%RUNTIME%" -X utf8 -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>&1
if errorlevel 1 (
 echo Python 3.11+ required. Install Python or configure uv.
 set "RC=2"
 goto done
)
"%RUNTIME%" -X utf8 scripts\tools\handoff.py %1
set "RC=%ERRORLEVEL%"
:done
popd
if /i not "%~2"=="--no-pause" pause
exit /b %RC%

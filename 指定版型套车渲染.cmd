@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  python -X utf8 scripts\studio\fit.py --open
) else (
  if "%~2"=="" (
    python -X utf8 scripts\studio\fit.py --open --svg "%~1"
  ) else (
    python -X utf8 scripts\studio\fit.py --open --model "%~1" --svg "%~2"
  )
)
if errorlevel 1 pause
endlocal

@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; if (-not (Get-Process Illustrator -ErrorAction SilentlyContinue)) {throw 'Please open the finished file in Illustrator first.'}; $ai=New-Object -ComObject Illustrator.Application; $ai.DoJavaScript((Get-Content -LiteralPath 'scripts/illustrator/generate_hail_cut.jsx' -Raw -Encoding UTF8))"
if errorlevel 1 pause

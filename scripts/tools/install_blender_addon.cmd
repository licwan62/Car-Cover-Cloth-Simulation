@echo off
setlocal
set "APP=%ProgramFiles%\Blender Foundation\Blender 5.2\blender.exe"
if not exist "%APP%" (
    echo Blender 5.2 not found. Install CarCover-Tools.zip from Blender Preferences.
    pause
    exit /b 1
)
tasklist /FI "IMAGENAME eq blender.exe" | findstr /i "blender.exe" >nul
if not errorlevel 1 (
    echo Please save your work and close Blender before installation.
    pause
    exit /b 1
)
"%APP%" -b --python-exit-code 1 --python "%~dp0install.py" -- CHECKSUM
if errorlevel 1 (
    echo Installation failed. Check the message above.
    pause
    exit /b 1
)
echo Installed. Open Blender to start.
pause

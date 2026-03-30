@echo off
setlocal

echo ========================================
echo   TweeterKeeper
echo ========================================
echo.

if exist "dist\TweeterKeeper.exe" del /f /q "dist\TweeterKeeper.exe" >nul 2>&1

set SCRIPT=tweeter_keeper_modified_v4.py

if not exist "%SCRIPT%" (
    echo FAILED: %SCRIPT% not found
    pause
    exit /b 1
)

where pyinstaller >nul 2>&1
if errorlevel 1 (
    pip install pyinstaller pystray pillow sounddevice numpy pycaw comtypes
) else (
    pip install pystray pillow sounddevice numpy pycaw comtypes >nul
)

echo building %SCRIPT% ...
pyinstaller --onefile --windowed --noconsole --name TweeterKeeper --hidden-import sounddevice --hidden-import numpy --hidden-import pycaw --hidden-import comtypes --collect-submodules pycaw --clean "%SCRIPT%"

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause

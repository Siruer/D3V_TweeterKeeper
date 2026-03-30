@echo off
setlocal

echo ========================================
echo   TweeterKeeper
if exist "dist\TweeterKeeper.exe" del /f /q "dist\TweeterKeeper.exe" >nul 2>&1
echo ========================================
echo.

set SCRIPT=tweeter_keeper_modified_v3.py

if not exist "%SCRIPT%" (
    echo FAILED: %SCRIPT% not found
    pause
    exit /b 1
)

where pyinstaller >nul 2>&1
if errorlevel 1 (
    pip install pyinstaller pystray pillow sounddevice numpy
)

echo building %SCRIPT% ...
pyinstaller --onefile --windowed --noconsole --name TweeterKeeper --hidden-import sounddevice --hidden-import numpy --clean "%SCRIPT%"

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause
